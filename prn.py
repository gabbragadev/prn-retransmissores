#!/usr/bin/env python3
"""
Rede por pacotes (PRN) com quatro retransmissores, emulada com UDP.

Um unico programa configuravel para os seis papeis:
    S  (sensor)          gera leituras e envia uma copia por caminho (R1 e R3)
    R1, R2, R3, R4       retransmissores (encaminham a primeira copia valida)
    C  (coletor)         salva cada leitura uma vez e registra duplicatas

Exemplos:
    python prn.py --papel C  --execucao T2_demo --saida resultados/T2
    python prn.py --papel R1 --execucao T2_demo --saida resultados/T2
    python prn.py --papel S  --execucao T2_demo --saida resultados/T2 --leituras 10

Somente biblioteca padrao (Python 3.8+).
"""

import argparse
import csv
import json
import os
import random
import signal
import socket
import sys
import time
from datetime import datetime

CAMPOS = ("origem", "destino", "sequencia", "ttl", "temperatura_c")
TAM_MAX = 65507


# --------------------------------------------------------------------------
# Configuracao
# --------------------------------------------------------------------------
def carregar_config(caminho):
    with open(caminho, encoding="utf-8") as f:
        cfg = json.load(f)
    host = cfg["host"]
    nos = cfg["nos"]
    # (host, porta) -> nome do no, para identificar o remetente de cada salto
    por_endereco = {(host, n["porta"]): nome for nome, n in nos.items()}
    return host, nos, por_endereco


# --------------------------------------------------------------------------
# Log de eventos (JSON Lines, um arquivo por no e por execucao)
# --------------------------------------------------------------------------
class Log:
    def __init__(self, execucao, no, pasta):
        os.makedirs(pasta, exist_ok=True)
        self.execucao = execucao
        self.no = no
        self.caminho = os.path.join(pasta, f"{execucao}_{no}.jsonl")
        self.arq = open(self.caminho, "a", encoding="utf-8", buffering=1)

    def evento(self, acao, origem=None, sequencia=None, remetente=None,
               proximo=None, ttl=None, detalhe=None):
        registro = {
            "execucao": self.execucao,
            "horario": datetime.now().isoformat(timespec="microseconds"),
            "no": self.no,
            "acao": acao,
            "origem": origem,
            "sequencia": sequencia,
            "remetente": remetente,
            "proximo": proximo,
            "ttl": ttl,
        }
        if detalhe is not None:
            registro["detalhe"] = detalhe
        linha = json.dumps(registro, ensure_ascii=False)
        self.arq.write(linha + "\n")
        self.arq.flush()
        print(linha, flush=True)

    def fechar(self):
        try:
            self.arq.close()
        except Exception:
            pass


# --------------------------------------------------------------------------
# Socket UDP: mesma porta fixa para envio e recepcao
# --------------------------------------------------------------------------
def criar_socket(host, porta):
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    # No Windows, um envio para porta fechada faz o proximo recvfrom gerar
    # WSAECONNRESET (10054). Desativamos esse comportamento quando possivel.
    if os.name == "nt" and hasattr(socket, "SIO_UDP_CONNRESET"):
        try:
            s.ioctl(socket.SIO_UDP_CONNRESET, False)
        except OSError:
            pass
    s.bind((host, porta))
    return s


def enviar(sock, log, pacote, destino_nome, destino_end, remetente=None):
    """Registra tentativa, envio aceito pelo socket ou erro. Retorna True se aceito."""
    dados = json.dumps(pacote, ensure_ascii=False).encode("utf-8")
    args = dict(origem=pacote["origem"], sequencia=pacote["sequencia"],
                remetente=remetente, proximo=destino_nome, ttl=pacote["ttl"])
    log.evento("envio_tentativa", **args)
    try:
        sock.sendto(dados, destino_end)
    except OSError as e:
        log.evento("envio_erro", detalhe=f"{type(e).__name__}: {e}", **args)
        return False
    log.evento("envio_aceito", **args)
    return True


# --------------------------------------------------------------------------
# Validacao de pacotes recebidos
# --------------------------------------------------------------------------
def _eh_int(v):
    return isinstance(v, int) and not isinstance(v, bool)


def validar(dados):
    """Retorna (pacote, None) se o formato for valido, ou (None, motivo)."""
    try:
        pacote = json.loads(dados.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as e:
        return None, f"JSON invalido: {e}"
    if not isinstance(pacote, dict):
        return None, "pacote nao e um objeto JSON"
    faltando = [c for c in CAMPOS if c not in pacote]
    if faltando:
        return None, f"campos ausentes: {faltando}"
    extras = [c for c in pacote if c not in CAMPOS]
    if extras:
        return None, f"campos inesperados: {extras}"
    if not isinstance(pacote["origem"], str) or not pacote["origem"]:
        return None, "origem deve ser texto nao vazio"
    if not isinstance(pacote["destino"], str) or not pacote["destino"]:
        return None, "destino deve ser texto nao vazio"
    if not _eh_int(pacote["sequencia"]) or pacote["sequencia"] < 1:
        return None, "sequencia deve ser inteiro >= 1"
    if not _eh_int(pacote["ttl"]):
        return None, "ttl deve ser inteiro"
    t = pacote["temperatura_c"]
    if not (isinstance(t, (int, float)) and not isinstance(t, bool)):
        return None, "temperatura_c deve ser numero"
    return pacote, None


def receber_valido(sock, log, por_endereco, permitidos):
    """
    Recebe um datagrama e aplica as validacoes comuns a R* e C:
    remetente permitido, formato/tipos, destino C e TTL nao negativo.
    Retorna (pacote, remetente) ou (None, None) se descartado.
    """
    try:
        dados, end = sock.recvfrom(TAM_MAX)
    except socket.timeout:
        return None, None
    except ConnectionResetError:
        # Aviso ICMP de porta fechada (Windows). Ignora e continua recebendo.
        return None, None
    except OSError as e:
        log.evento("erro_recepcao", detalhe=f"{type(e).__name__}: {e}")
        return None, None

    remetente = por_endereco.get(end)
    if remetente not in permitidos:
        log.evento("erro_remetente", remetente=f"{end[0]}:{end[1]}",
                   detalhe=f"remetente nao permitido (aceita {permitidos})")
        return None, None

    pacote, motivo = validar(dados)
    if pacote is None:
        log.evento("erro_formato", remetente=remetente, detalhe=motivo)
        return None, None

    ident = dict(origem=pacote["origem"], sequencia=pacote["sequencia"],
                 remetente=remetente, ttl=pacote["ttl"])
    log.evento("recepcao", **ident)

    if pacote["destino"] != "C":
        log.evento("erro_destino", detalhe=f"destino {pacote['destino']!r}", **ident)
        return None, None
    if pacote["ttl"] < 0:
        log.evento("descarte_ttl_negativo", **ident)
        return None, None
    return pacote, remetente


# --------------------------------------------------------------------------
# Papeis
# --------------------------------------------------------------------------
def rodar_sensor(a, host, nos, log):
    sock = criar_socket(host, nos["S"]["porta"])
    caminhos = nos["S"]["envia_para"]          # ["R1", "R3"]
    if a.somente_para:
        caminhos = [a.somente_para]
    log.evento("inicio", detalhe={"ttl_inicial": a.ttl_inicial, "leituras": a.leituras,
                                  "intervalo_s": a.intervalo, "caminhos": caminhos,
                                  "copias_por_vizinho": a.copias})
    rnd = random.Random(a.semente)
    seq = 0
    for i in range(1, a.leituras + 1):
        seq += 1
        temperatura = round(rnd.uniform(20.0, 35.0), 1)
        base = {"origem": "S", "destino": "C", "sequencia": seq,
                "ttl": a.ttl_inicial, "temperatura_c": temperatura}
        log.evento("leitura_gerada", origem="S", sequencia=seq, ttl=a.ttl_inicial,
                   detalhe={"temperatura_c": temperatura})
        for viz in caminhos:
            for _ in range(a.copias):
                copia = dict(base, ttl=a.ttl_inicial - 1)   # copia independente
                enviar(sock, log, copia, viz, (host, nos[viz]["porta"]))

        if a.pausa_apos and seq == a.pausa_apos and i < a.leituras:
            log.evento("pausa", sequencia=seq,
                       detalhe="sensor pausado; aguardando retomada")
            if a.arquivo_retomada:
                while not os.path.exists(a.arquivo_retomada):
                    time.sleep(0.2)
            else:
                input(f"[S] Pausado apos a leitura {seq}. "
                      "Desligue os nos indicados e pressione ENTER para retomar...")
            log.evento("retomada", sequencia=seq + 1)
            continue          # retoma imediatamente a partir da proxima leitura

        if i < a.leituras:
            time.sleep(a.intervalo)
    log.evento("fim", detalhe={"leituras_geradas": seq})
    sock.close()


def rodar_retransmissor(a, host, nos, por_endereco, log):
    me = nos[a.papel]
    proximo = me["envia_para"][0]
    destino_end = (host, nos[proximo]["porta"])
    sock = criar_socket(host, me["porta"])
    sock.settimeout(0.5)
    encaminhados = set()                       # identificadores (origem, sequencia)
    log.evento("inicio", detalhe={"porta": me["porta"], "recebe_de": me["recebe_de"],
                                  "envia_para": proximo})
    while not PARAR:
        pacote, remetente = receber_valido(sock, log, por_endereco, me["recebe_de"])
        if pacote is None:
            continue
        ident = (pacote["origem"], pacote["sequencia"])
        info = dict(origem=pacote["origem"], sequencia=pacote["sequencia"],
                    remetente=remetente, ttl=pacote["ttl"])
        if ident in encaminhados:
            log.evento("descarte_duplicata", **info)
            continue
        if pacote["ttl"] == 0:
            log.evento("descarte_ttl", detalhe="limite de saltos (TTL 0)", **info)
            continue
        saida = dict(pacote, ttl=pacote["ttl"] - 1)
        if enviar(sock, log, saida, proximo, destino_end, remetente=remetente):
            encaminhados.add(ident)            # so apos o socket aceitar o envio
    log.evento("fim", detalhe={"encaminhados": len(encaminhados)})
    sock.close()


def rodar_coletor(a, host, nos, por_endereco, log):
    me = nos["C"]
    sock = criar_socket(host, me["porta"])
    sock.settimeout(0.5)
    os.makedirs(a.saida, exist_ok=True)
    caminho_csv = os.path.join(a.saida, f"{a.execucao}_leituras_C.csv")
    novo = not os.path.exists(caminho_csv)
    arq = open(caminho_csv, "a", newline="", encoding="utf-8", buffering=1)
    w = csv.writer(arq)
    if novo:
        w.writerow(["execucao", "horario", "origem", "sequencia", "temperatura_c",
                    "ttl_recebido", "ultimo_retransmissor"])
    salvos = set()
    duplicatas = 0
    log.evento("inicio", detalhe={"porta": me["porta"], "recebe_de": me["recebe_de"],
                                  "csv": os.path.basename(caminho_csv)})
    while not PARAR:
        pacote, remetente = receber_valido(sock, log, por_endereco, me["recebe_de"])
        if pacote is None:
            continue
        ident = (pacote["origem"], pacote["sequencia"])
        info = dict(origem=pacote["origem"], sequencia=pacote["sequencia"],
                    remetente=remetente, ttl=pacote["ttl"])
        if ident in salvos:
            duplicatas += 1
            log.evento("duplicata", **info)
            continue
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
PARAR = False


def _parar(*_):
    global PARAR
    PARAR = True


def main():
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

    signal.signal(signal.SIGINT, _parar)
    signal.signal(signal.SIGTERM, _parar)
    if hasattr(signal, "SIGBREAK"):          # Windows (CTRL_BREAK_EVENT)
        signal.signal(signal.SIGBREAK, _parar)

    host, nos, por_endereco = carregar_config(a.config)
    log = Log(a.execucao, a.papel, a.saida)
    try:
        if a.papel == "S":
            rodar_sensor(a, host, nos, log)
        elif a.papel == "C":
            rodar_coletor(a, host, nos, por_endereco, log)
        else:
            rodar_retransmissor(a, host, nos, por_endereco, log)
    finally:
        log.fechar()


if __name__ == "__main__":
    sys.exit(main())
