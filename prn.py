#!/usr/bin/env python3
"""
rede por pacotes (PRN) com quatro retransmissores, emulada com UDP.

um unico programa configuravel para os seis papeis:
    S  (sensor)          gera leituras e envia uma copia por caminho (R1 e R3)
    R1, R2, R3, R4       retransmissores (encaminham a primeira copia valida)
    C  (coletor)         salva cada leitura uma vez e registra duplicatas

exemplos:
    python prn.py --papel C  --execucao T2_demo --saida resultados/T2
    python prn.py --papel R1 --execucao T2_demo --saida resultados/T2
    python prn.py --papel S  --execucao T2_demo --saida resultados/T2 --leituras 10

somente biblioteca padrao (Python 3.8+).
"""

# todas as bibliotecas abaixo ja vem com o Python; nada precisa ser instalado.
import argparse                 # le os parametros da linha de comando (--papel, --leituras...)
import csv                      # grava as leituras salvas pelo coletor
import json                     # formato do pacote e das linhas de log
import os                       # caminhos de arquivos e pastas
import random                   # sorteia a temperatura ficticia
import signal                   # trata Ctrl+C e o pedido de encerramento
import socket                   # comunicacao UDP entre os nos
import sys                      # codigo de saida do programa
import time                     # espera entre leituras
from datetime import datetime   # horario de cada evento

# os cinco campos obrigatorios do pacote (secao 4 do enunciado).
CAMPOS = ("origem", "destino", "sequencia", "ttl", "temperatura_c")
# maior tamanho possivel de um datagrama UDP em IPv4; usado como buffer do recvfrom.
TAM_MAX = 65507


# --------------------------------------------------------------------------
# configuracao
# --------------------------------------------------------------------------
def carregar_config(caminho):
    # le o config.json com as portas e a tabela de vizinhos.
    with open(caminho, encoding="utf-8") as f:
        cfg = json.load(f)
    host = cfg["host"]          # endereco local: todos os nos rodam no mesmo computador
    nos = cfg["nos"]            # porta, recebe_de e envia_para de cada no
    # (host, porta) -> nome do no, para identificar o remetente de cada salto
    # ex.: ("127.0.0.1", 5001) -> "R1". o pacote nao diz quem fez o salto;
    # isso e descoberto pela porta de origem do datagrama.
    por_endereco = {(host, n["porta"]): nome for nome, n in nos.items()}
    return host, nos, por_endereco


# --------------------------------------------------------------------------
# log de eventos (JSON Lines, um arquivo por no e por execucao)
# --------------------------------------------------------------------------
class Log:
    def __init__(self, execucao, no, pasta):
        os.makedirs(pasta, exist_ok=True)       # cria a pasta do teste, se ainda nao existir
        self.execucao = execucao                # identificador da execucao (ex.: T2_20261126-150608)
        self.no = no                            # nome do no dono deste log (S, R1, ..., C)
        # um arquivo por no e por execucao: <execucao>_<no>.jsonl
        self.caminho = os.path.join(pasta, f"{execucao}_{no}.jsonl")
        # modo "a" acrescenta linhas; buffering=1 grava linha a linha.
        self.arq = open(self.caminho, "a", encoding="utf-8", buffering=1)

    def evento(self, acao, origem=None, sequencia=None, remetente=None,
               proximo=None, ttl=None, detalhe=None):
        # monta um evento com os campos exigidos na secao 9 do enunciado.
        registro = {
            "execucao": self.execucao,
            # microssegundos: varios eventos acontecem no mesmo milissegundo.
            "horario": datetime.now().isoformat(timespec="microseconds"),
            "no": self.no,
            "acao": acao,               # o que aconteceu (recepcao, envio_aceito, duplicata...)
            "origem": origem,           # quem gerou a leitura (sempre S)
            "sequencia": sequencia,     # numero da leitura
            "remetente": remetente,     # quem fez este salto
            "proximo": proximo,         # para quem o pacote foi enviado, quando houver
            "ttl": ttl,                 # TTL do pacote neste evento
        }
        if detalhe is not None:         # informacao extra opcional (motivo de erro, temperatura...)
            registro["detalhe"] = detalhe
        linha = json.dumps(registro, ensure_ascii=False)
        self.arq.write(linha + "\n")    # uma linha JSON por evento
        self.arq.flush()                # grava na hora: se o processo cair, nada se perde
        print(linha, flush=True)        # mostra o evento no terminal do no

    def fechar(self):
        # fecha o arquivo de log no fim, sem quebrar se ja estiver fechado.
        try:
            self.arq.close()
        except Exception:
            pass


# --------------------------------------------------------------------------
# socket UDP: mesma porta fixa para envio e recepcao
# --------------------------------------------------------------------------
def criar_socket(host, porta):
    # AF_INET = IPv4; SOCK_DGRAM = UDP (datagramas, sem conexao e sem confirmacao).
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    # no Windows, um envio para porta fechada faz o proximo recvfrom gerar
    # WSAECONNRESET (10054). desativamos esse comportamento quando possivel.
    if os.name == "nt" and hasattr(socket, "SIO_UDP_CONNRESET"):
        try:
            s.ioctl(socket.SIO_UDP_CONNRESET, False)
        except OSError:
            pass
    # prende o socket na porta fixa do no. o mesmo socket envia e recebe,
    # entao todo pacote sai com esta porta de origem.
    s.bind((host, porta))
    return s


def enviar(sock, log, pacote, destino_nome, destino_end, remetente=None):
    """registra tentativa, envio aceito pelo socket ou erro. retorna True se aceito."""
    dados = json.dumps(pacote, ensure_ascii=False).encode("utf-8")     # pacote -> JSON -> bytes
    # campos comuns aos tres registros deste envio.
    args = dict(origem=pacote["origem"], sequencia=pacote["sequencia"],
                remetente=remetente, proximo=destino_nome, ttl=pacote["ttl"])
    log.evento("envio_tentativa", **args)       # 1) antes de enviar
    try:
        sock.sendto(dados, destino_end)         # envia o datagrama ao proximo no
    except OSError as e:
        log.evento("envio_erro", detalhe=f"{type(e).__name__}: {e}", **args)   # 2) o socket recusou
        return False
    # 3) o socket aceitou. isso NAO prova que o pacote chegou: UDP nao confirma.
    #    A chegada aparece como "recepcao" no log do proximo no.
    log.evento("envio_aceito", **args)
    return True


# --------------------------------------------------------------------------
# validacao de pacotes recebidos
# --------------------------------------------------------------------------
def _eh_int(v):
    # em Python, True/False tambem contam como int; aqui so vale inteiro de verdade.
    return isinstance(v, int) and not isinstance(v, bool)


def validar(dados):
    """retorna (pacote, None) se o formato for valido, ou (None, motivo)."""
    # 1) precisa ser JSON valido em UTF-8.
    try:
        pacote = json.loads(dados.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as e:
        return None, f"JSON invalido: {e}"
    # 2) precisa ser um objeto JSON (dicionario), nao uma lista ou um numero.
    if not isinstance(pacote, dict):
        return None, "pacote nao e um objeto JSON"
    # 3) nao pode faltar nenhum dos cinco campos...
    faltando = [c for c in CAMPOS if c not in pacote]
    if faltando:
        return None, f"campos ausentes: {faltando}"
    # ... nem sobrar campo desconhecido.
    extras = [c for c in pacote if c not in CAMPOS]
    if extras:
        return None, f"campos inesperados: {extras}"
    # 4) tipos de cada campo.
    if not isinstance(pacote["origem"], str) or not pacote["origem"]:
        return None, "origem deve ser texto nao vazio"
    if not isinstance(pacote["destino"], str) or not pacote["destino"]:
        return None, "destino deve ser texto nao vazio"
    if not _eh_int(pacote["sequencia"]) or pacote["sequencia"] < 1:
        return None, "sequencia deve ser inteiro >= 1"
    if not _eh_int(pacote["ttl"]):          # o sinal do TTL e conferido depois, em receber_valido
        return None, "ttl deve ser inteiro"
    t = pacote["temperatura_c"]
    if not (isinstance(t, (int, float)) and not isinstance(t, bool)):
        return None, "temperatura_c deve ser numero"
    return pacote, None                     # formato valido


def receber_valido(sock, log, por_endereco, permitidos):
    """
    recebe um datagrama e aplica as validacoes comuns a R* e C:
    remetente permitido, formato/tipos, destino C e TTL nao negativo.
    retorna (pacote, remetente) ou (None, None) se descartado.
    """
    try:
        # espera um datagrama (no maximo 0,5 s, pelo settimeout do no).
        # "end" e o (endereco, porta) de quem mandou.
        dados, end = sock.recvfrom(TAM_MAX)
    except socket.timeout:
        return None, None               # nada chegou: o laco do no tenta de novo
    except ConnectionResetError:
        # aviso ICMP de porta fechada (Windows). ignora e continua recebendo.
        return None, None
    except OSError as e:
        log.evento("erro_recepcao", detalhe=f"{type(e).__name__}: {e}")
        return None, None

    # checagem 1: o remetente (porta de origem) esta na lista recebe_de deste no?
    remetente = por_endereco.get(end)
    if remetente not in permitidos:
        log.evento("erro_remetente", remetente=f"{end[0]}:{end[1]}",
                   detalhe=f"remetente nao permitido (aceita {permitidos})")
        return None, None

    # checagem 2: formato e tipos dos campos.
    pacote, motivo = validar(dados)
    if pacote is None:
        log.evento("erro_formato", remetente=remetente, detalhe=motivo)
        return None, None

    # passou nas duas: registra a recepcao (prova de que o pacote chegou a este no).
    ident = dict(origem=pacote["origem"], sequencia=pacote["sequencia"],
                 remetente=remetente, ttl=pacote["ttl"])
    log.evento("recepcao", **ident)

    # checagem 3: o destino precisa ser o coletor C.
    if pacote["destino"] != "C":
        log.evento("erro_destino", detalhe=f"destino {pacote['destino']!r}", **ident)
        return None, None
    # checagem 4: TTL negativo e invalido.
    if pacote["ttl"] < 0:
        log.evento("descarte_ttl_negativo", **ident)
        return None, None
    return pacote, remetente            # pacote valido, pronto para o papel do no


# --------------------------------------------------------------------------
# papeis
# --------------------------------------------------------------------------
def rodar_sensor(a, host, nos, log):
    sock = criar_socket(host, nos["S"]["porta"])     # socket na porta fixa de S (5000)
    caminhos = nos["S"]["envia_para"]          # ["R1", "R3"]
    if a.somente_para:                         # usado so no T7: envia apenas para R1
        caminhos = [a.somente_para]
    log.evento("inicio", detalhe={"ttl_inicial": a.ttl_inicial, "leituras": a.leituras,
                                  "intervalo_s": a.intervalo, "caminhos": caminhos,
                                  "copias_por_vizinho": a.copias})
    rnd = random.Random(a.semente)             # gerador das temperaturas (semente opcional)
    seq = 0                                    # a sequencia comeca em 1 (soma antes de usar)
    for i in range(1, a.leituras + 1):
        seq += 1
        temperatura = round(rnd.uniform(20.0, 35.0), 1)     # temperatura ficticia em graus C
        # pacote base com o TTL inicial (3): o valor "antes do primeiro envio".
        base = {"origem": "S", "destino": "C", "sequencia": seq,
                "ttl": a.ttl_inicial, "temperatura_c": temperatura}
        log.evento("leitura_gerada", origem="S", sequencia=seq, ttl=a.ttl_inicial,
                   detalhe={"temperatura_c": temperatura})
        # uma copia por caminho (R1 e R3), com a mesma sequencia e temperatura.
        for viz in caminhos:
            for _ in range(a.copias):          # 1 copia normalmente; 2 no T7
                # cada copia sai do sensor com TTL 2 (TTL inicial - 1), como pede o enunciado.
                copia = dict(base, ttl=a.ttl_inicial - 1)   # copia independente
                enviar(sock, log, copia, viz, (host, nos[viz]["porta"]))

        # pausa usada em T3, T4 e T5: depois das duas copias da leitura 10.
        if a.pausa_apos and seq == a.pausa_apos and i < a.leituras:
            log.evento("pausa", sequencia=seq,
                       detalhe="sensor pausado; aguardando retomada")
            if a.arquivo_retomada:
                # pelo script de testes: espera o arquivo de retomada aparecer.
                while not os.path.exists(a.arquivo_retomada):
                    time.sleep(0.2)
            else:
                # rodando a mao: espera o ENTER no terminal do sensor.
                input(f"[S] Pausado apos a leitura {seq}. "
                      "Desligue os nos indicados e pressione ENTER para retomar...")
            log.evento("retomada", sequencia=seq + 1)
            continue          # retoma imediatamente a partir da proxima leitura

        if i < a.leituras:
            time.sleep(a.intervalo)            # espera 2 s ate a proxima leitura
    log.evento("fim", detalhe={"leituras_geradas": seq})
    sock.close()


def rodar_retransmissor(a, host, nos, por_endereco, log):
    me = nos[a.papel]                          # dados deste no (R1, R2, R3 ou R4)
    proximo = me["envia_para"][0]              # o unico proximo no do caminho
    destino_end = (host, nos[proximo]["porta"])
    sock = criar_socket(host, me["porta"])
    sock.settimeout(0.5)                       # acorda a cada 0,5 s para checar se deve parar
    encaminhados = set()                       # identificadores (origem, sequencia)
    log.evento("inicio", detalhe={"porta": me["porta"], "recebe_de": me["recebe_de"],
                                  "envia_para": proximo})
    while not PARAR:
        # recebe um pacote ja validado (remetente, formato, destino e TTL >= 0).
        pacote, remetente = receber_valido(sock, log, por_endereco, me["recebe_de"])
        if pacote is None:
            continue                           # nada chegou ou o pacote foi descartado
        ident = (pacote["origem"], pacote["sequencia"])     # identificador da leitura
        info = dict(origem=pacote["origem"], sequencia=pacote["sequencia"],
                    remetente=remetente, ttl=pacote["ttl"])
        # ja encaminhei esta leitura? entao e repeticao: descarta.
        if ident in encaminhados:
            log.evento("descarte_duplicata", **info)
            continue
        # TTL 0: acabaram os saltos permitidos.
        if pacote["ttl"] == 0:
            log.evento("descarte_ttl", detalhe="limite de saltos (TTL 0)", **info)
            continue
        # cria a copia de saida com o TTL reduzido em 1 e envia ao proximo no.
        saida = dict(pacote, ttl=pacote["ttl"] - 1)
        if enviar(sock, log, saida, proximo, destino_end, remetente=remetente):
            encaminhados.add(ident)            # so apos o socket aceitar o envio
    log.evento("fim", detalhe={"encaminhados": len(encaminhados)})
    sock.close()


def rodar_coletor(a, host, nos, por_endereco, log):
    me = nos["C"]
    sock = criar_socket(host, me["porta"])     # porta fixa de C (5005)
    sock.settimeout(0.5)
    os.makedirs(a.saida, exist_ok=True)
    # arquivo CSV com as leituras salvas: <execucao>_leituras_C.csv
    caminho_csv = os.path.join(a.saida, f"{a.execucao}_leituras_C.csv")
    novo = not os.path.exists(caminho_csv)
    arq = open(caminho_csv, "a", newline="", encoding="utf-8", buffering=1)
    w = csv.writer(arq)
    if novo:                                   # cabecalho so na primeira vez
        w.writerow(["execucao", "horario", "origem", "sequencia", "temperatura_c",
                    "ttl_recebido", "ultimo_retransmissor"])
    salvos = set()                             # identificadores ja gravados no CSV
    duplicatas = 0                             # quantas copias repetidas chegaram
    log.evento("inicio", detalhe={"porta": me["porta"], "recebe_de": me["recebe_de"],
                                  "csv": os.path.basename(caminho_csv)})
    while not PARAR:
        # mesmas checagens dos retransmissores; aqui so R2 e R4 sao aceitos.
        # TTL 0 e aceito: e o valor normal de quem chega ao destino.
        pacote, remetente = receber_valido(sock, log, por_endereco, me["recebe_de"])
        if pacote is None:
            continue
        ident = (pacote["origem"], pacote["sequencia"])
        info = dict(origem=pacote["origem"], sequencia=pacote["sequencia"],
                    remetente=remetente, ttl=pacote["ttl"])
        # segunda copia da mesma leitura (veio pelo outro caminho): so registra.
        if ident in salvos:
            duplicatas += 1
            log.evento("duplicata", **info)
            continue
        # primeira copia: grava no CSV com horario e ultimo retransmissor (R2 ou R4).
        salvos.add(ident)
        horario = datetime.now().isoformat(timespec="microseconds")
        w.writerow([a.execucao, horario, pacote["origem"], pacote["sequencia"],
                    pacote["temperatura_c"], pacote["ttl"], remetente])
        arq.flush()
        log.evento("entrega_unica", detalhe={"temperatura_c": pacote["temperatura_c"]},
                   **info)
    log.evento("fim", detalhe={"leituras_unicas": len(salvos), "duplicatas": duplicatas})
    arq.close()
    sock.close()


# --------------------------------------------------------------------------
# os lacos do retransmissor e do coletor rodam enquanto PARAR for False.
PARAR = False


def _parar(*_):
    # chamada no Ctrl+C ou no pedido de encerramento: o laco termina na proxima volta,
    # registra "fim" e fecha os arquivos direito.
    global PARAR
    PARAR = True


def main():
    # parametros de linha de comando. os valores padrao sao os do enunciado.
    p = argparse.ArgumentParser(description="No da rede PRN com retransmissores (UDP)")
    p.add_argument("--papel", required=True, choices=["S", "R1", "R2", "R3", "R4", "C"])
    p.add_argument("--execucao", required=True, help="identificador da execucao (vai nos logs e nomes de arquivo)")
    p.add_argument("--saida", required=True, help="pasta do teste para logs e leituras")
    p.add_argument("--config", default=os.path.join(os.path.dirname(os.path.abspath(__file__)), "config.json"))
    # opcoes do sensor
    p.add_argument("--leituras", type=int, default=10)
    p.add_argument("--intervalo", type=float, default=2.0, help="segundos entre leituras")
    p.add_argument("--ttl-inicial", type=int, default=3)
    p.add_argument("--pausa-apos", type=int, default=0, help="pausar apos enviar esta leitura (0 = sem pausa)")
    p.add_argument("--arquivo-retomada", default=None, help="retoma quando este arquivo existir (senao, ENTER)")
    p.add_argument("--somente-para", choices=["R1", "R3"], default=None, help="enviar so para este vizinho (T7)")
    p.add_argument("--copias", type=int, default=1, help="copias identicas por vizinho (T7 usa 2)")
    p.add_argument("--semente", type=int, default=None, help="semente das temperaturas ficticias")
    a = p.parse_args()

    # Ctrl+C, encerramento do sistema e CTRL_BREAK do Windows chamam _parar.
    signal.signal(signal.SIGINT, _parar)
    signal.signal(signal.SIGTERM, _parar)
    if hasattr(signal, "SIGBREAK"):          # Windows (CTRL_BREAK_EVENT)
        signal.signal(signal.SIGBREAK, _parar)

    host, nos, por_endereco = carregar_config(a.config)
    log = Log(a.execucao, a.papel, a.saida)
    try:
        # O papel escolhe qual funcao este processo executa.
        if a.papel == "S":
            rodar_sensor(a, host, nos, log)
        elif a.papel == "C":
            rodar_coletor(a, host, nos, por_endereco, log)
        else:
            rodar_retransmissor(a, host, nos, por_endereco, log)
    finally:
        log.fechar()                         # fecha o log mesmo se der erro


# executa main() so quando o arquivo e rodado diretamente (python prn.py ...).
if __name__ == "__main__":
    sys.exit(main())
