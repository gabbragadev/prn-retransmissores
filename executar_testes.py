#!/usr/bin/env python3
"""
Executa os testes obrigatorios (T1 a T7) e o teste extra de validacao (T8).

Cada teste:
  - limpa a pasta resultados/<TESTE>/ e gera um identificador de execucao novo;
  - inicia os receptores (C, R2, R4, R1, R3) antes do sensor;
  - em T3, T4 e T5 pausa o sensor apos a leitura 10, aguarda as mensagens em
    transito, desliga os nos indicados, registra a interrupcao e retoma na 11;
  - ao final aguarda pelo menos 5 s antes de encerrar os receptores.

Uso:
    python executar_testes.py            # todos
    python executar_testes.py T2 T4      # apenas alguns
"""

# Bibliotecas padrao do Python; nada precisa ser instalado.
# subprocess abre cada no como um processo separado; shutil apaga a pasta do teste anterior.
import json
import os
import shutil
import signal
import socket
import subprocess
import sys
import time
from datetime import datetime

# Caminhos da pasta do projeto, do prn.py e da pasta de resultados.
AQUI = os.path.dirname(os.path.abspath(__file__))
PRN = os.path.join(AQUI, "prn.py")
RESULTADOS = os.path.join(AQUI, "resultados")
# Le o mesmo config.json dos nos para saber o host e as portas (usados no T8).
with open(os.path.join(AQUI, "config.json"), encoding="utf-8") as _f:
    CFG = json.load(_f)
HOST = CFG["host"]
PORTA = {n: v["porta"] for n, v in CFG["nos"].items()}

# Todos os nos, e a ordem em que os receptores sobem: do fim do caminho para o comeco,
# todos antes do sensor, como pede o enunciado.
TODOS = ["S", "R1", "R2", "R3", "R4", "C"]
ORDEM_RECEPTORES = ["C", "R2", "R4", "R1", "R3"]

# Definicao de cada teste: quais nos rodam, parametros do sensor e quem desligar na pausa.
# Os valores sao os da secao 8 do enunciado.
TESTES = {
    "T1": dict(descricao="Um caminho: executar S R1 R2 e C",
               nos=["S", "R1", "R2", "C"], sensor=["--leituras", "10"]),
    "T2": dict(descricao="Dois caminhos: executar os seis nos",
               nos=TODOS, sensor=["--leituras", "10"]),
    "T3": dict(descricao="Falha de R1 durante a pausa apos a leitura 10",
               nos=TODOS, sensor=["--leituras", "20", "--pausa-apos", "10"], desligar=["R1"]),
    "T4": dict(descricao="Falha de R2 durante a pausa apos a leitura 10",
               nos=TODOS, sensor=["--leituras", "20", "--pausa-apos", "10"], desligar=["R2"]),
    "T5": dict(descricao="Dois caminhos interrompidos (R2 e R4) apos a leitura 10",
               nos=TODOS, sensor=["--leituras", "20", "--pausa-apos", "10"], desligar=["R2", "R4"]),
    "T6": dict(descricao="TTL insuficiente: todos com TTL inicial 2",
               nos=TODOS, sensor=["--leituras", "10", "--ttl-inicial", "2"]),
    "T7": dict(descricao="Pacote repetido: S envia duas copias identicas de uma leitura a R1",
               nos=["S", "R1", "R2", "C"],
               sensor=["--leituras", "1", "--somente-para", "R1", "--copias", "2"]),
    "T8": dict(descricao="(Extra) Validacao: pacotes invalidos e remetentes nao permitidos",
               nos=["R1", "R2", "C"], injetar=True),
}


# Horario atual com microssegundos, igual ao dos logs dos nos.
def agora():
    return datetime.now().isoformat(timespec="microseconds")


# Controla os processos de um teste e grava o log do orquestrador.
class Orquestrador:
    def __init__(self, teste, execucao, pasta):
        self.teste, self.execucao, self.pasta = teste, execucao, pasta
        self.procs = {}
        self.log = open(os.path.join(pasta, f"{execucao}_orquestrador.jsonl"), "a",
                        encoding="utf-8", buffering=1)

    # Registra no log o que o script fez (no iniciado, desligado, interrupcao...).
    def evento(self, acao, **extra):
        reg = {"execucao": self.execucao, "horario": agora(), "no": "orquestrador",
               "acao": acao, **extra}
        self.log.write(json.dumps(reg, ensure_ascii=False) + "\n")
        print(f"  [{reg['horario'][11:23]}] {acao} {extra if extra else ''}")

    # Inicia um no: python prn.py --papel <papel> ... como um processo separado.
    # A saida na tela e descartada (o log ja tem tudo); erros vao para um arquivo .err.
    def iniciar(self, papel, extra=()):
        cmd = [sys.executable, PRN, "--papel", papel, "--execucao", self.execucao,
               "--saida", self.pasta, *extra]
        kw = {}
        # No Windows, um grupo de processo proprio permite encerrar o no com CTRL_BREAK.
        if os.name == "nt":
            kw["creationflags"] = subprocess.CREATE_NEW_PROCESS_GROUP
        self.procs[papel] = subprocess.Popen(cmd, stdout=subprocess.DEVNULL,
                                             stderr=open(os.path.join(self.pasta, f"{self.execucao}_{papel}.err"), "w"),
                                             **kw)
        self.evento("no_iniciado", papel=papel, pid=self.procs[papel].pid)

    # Simula a falha: kill() derruba o processo na hora, como um radio que fica sem bateria.
    def desligar(self, papel):
        """Simula a queda do no: encerra o processo abruptamente."""
        p = self.procs.pop(papel)
        p.kill()
        p.wait()
        self.evento("no_desligado", papel=papel)

    # Fim do teste: pede para cada no encerrar com calma (ele registra "fim" e fecha os arquivos);
    # se nao parar em 5 s, encerra a forca.
    def encerrar_todos(self):
        for papel, p in list(self.procs.items()):
            if p.poll() is None:
                if os.name == "nt":
                    p.send_signal(signal.CTRL_BREAK_EVENT)
                else:
                    p.terminate()
        for papel, p in list(self.procs.items()):
            try:
                p.wait(timeout=5)
            except subprocess.TimeoutExpired:
                p.kill()
            self.evento("no_encerrado", papel=papel)
        self.procs.clear()
        self.log.close()


# Le o log de um no a cada 0,2 s ate aparecer a acao pedida (limite de 120 s).
# E assim que o script descobre que o sensor pausou depois da leitura 10.
def esperar_acao(caminho_log, acao, timeout=120):
    fim = time.time() + timeout
    while time.time() < fim:
        if os.path.exists(caminho_log):
            with open(caminho_log, encoding="utf-8") as f:
                for linha in f:
                    if f'"acao": "{acao}"' in linha:
                        return True
        time.sleep(0.2)
    return False


# Teste extra T8 (nao exigido): manda pacotes com problema para mostrar a validacao.
def injetar_invalidos(o):
    """T8: envia pacotes problematicos para R1 e C e, por fim, um pacote valido."""
    bom = {"origem": "S", "destino": "C", "sequencia": 1, "ttl": 2, "temperatura_c": 25.0}
    # Cada caso: (nome, conteudo). So o primeiro nao e JSON; os outros tem um campo errado.
    casos = [
        ("JSON malformado", b"{origem: S, ttl: 2"),
        ("campo ausente (sem ttl)", {k: v for k, v in bom.items() if k != "ttl"}),
        ("ttl como texto", dict(bom, sequencia=2, ttl="2")),
        ("temperatura como texto", dict(bom, sequencia=3, temperatura_c="quente")),
        ("ttl negativo", dict(bom, sequencia=4, ttl=-1)),
        ("destino errado", dict(bom, sequencia=5, destino="X")),
    ]
    # Usa a porta de S, para que o remetente seja aceito e so o conteudo seja testado
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    s.bind((HOST, PORTA["S"]))
    for nome, pac in casos:
        dados = pac if isinstance(pac, bytes) else json.dumps(pac).encode()
        s.sendto(dados, (HOST, PORTA["R1"]))
        o.evento("injecao", caso=nome, de="S", para="R1")
        time.sleep(0.3)
    # Remetente nao permitido: S tentando falar direto com C (pula os retransmissores)
    s.sendto(json.dumps(dict(bom, sequencia=6)).encode(), (HOST, PORTA["C"]))
    o.evento("injecao", caso="S enviando direto para C", de="S", para="C")
    time.sleep(0.3)
    # Remetente desconhecido: porta fora da tabela
    x = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    x.bind((HOST, 0))
    x.sendto(json.dumps(dict(bom, sequencia=7)).encode(), (HOST, PORTA["R1"]))
    o.evento("injecao", caso="porta desconhecida", de=f"{HOST}:{x.getsockname()[1]}", para="R1")
    x.close()
    time.sleep(0.3)
    # Pacote valido no fim: mostra que os nos continuam funcionando apos os erros
    s.sendto(json.dumps(dict(bom, sequencia=8)).encode(), (HOST, PORTA["R1"]))
    o.evento("injecao", caso="pacote valido (seq 8)", de="S", para="R1")
    s.close()


# Executa um teste completo, do inicio ao fim.
def executar(teste):
    cfg = TESTES[teste]
    pasta = os.path.join(RESULTADOS, teste)
    # Cada teste comeca com a pasta limpa (registros reiniciados).
    shutil.rmtree(pasta, ignore_errors=True)
    os.makedirs(pasta)
    # Identificador da execucao (ex.: T3_20261126-150633): vai no nome dos arquivos e em cada log.
    execucao = f"{teste}_{datetime.now().strftime('%Y%m%d-%H%M%S')}"
    print(f"\n=== {teste}: {cfg['descricao']}  (execucao {execucao})")
    o = Orquestrador(teste, execucao, pasta)
    o.evento("teste_inicio", teste=teste, descricao=cfg["descricao"], nos=cfg["nos"])

    # Inicia os receptores antes do sensor.
    for papel in ORDEM_RECEPTORES:
        if papel in cfg["nos"]:
            o.iniciar(papel)
    time.sleep(1.0)                         # receptores prontos antes do sensor

    # T8: so injeta os pacotes; os demais testes iniciam o sensor.
    if cfg.get("injetar"):
        injetar_invalidos(o)
    else:
        # Parametros do sensor deste teste; nos testes com falha, o sensor espera o arquivo de retomada.
        extra = list(cfg["sensor"])
        retomada = None
        if cfg.get("desligar"):
            retomada = os.path.join(pasta, f"{execucao}.retomar")
            extra += ["--arquivo-retomada", retomada]
        o.iniciar("S", extra)

        if cfg.get("desligar"):
            # T3, T4 e T5: espera o sensor pausar apos a leitura 10, aguarda os pacotes em transito,
            # desliga os nos indicados, registra a interrupcao e libera a retomada na leitura 11.
            log_s = os.path.join(pasta, f"{execucao}_S.jsonl")
            if not esperar_acao(log_s, "pausa"):
                raise RuntimeError("sensor nao pausou")
            o.evento("sensor_pausado", apos_leitura=10)
            time.sleep(2.0)                 # processa mensagens em transito
            for papel in cfg["desligar"]:
                o.desligar(papel)
            o.evento("interrupcao_registrada", nos_desligados=cfg["desligar"],
                     detalhe="nos desligados durante a pausa; sensor retoma na leitura 11")
            time.sleep(1.0)
            open(retomada, "w").close()
            o.evento("sensor_retomado", a_partir_da_leitura=11)

        # Espera o sensor terminar todas as leituras.
        o.procs["S"].wait()
        o.evento("sensor_finalizado")

    # Fim do teste: espera os pacotes pendentes, encerra os nos e limpa arquivos auxiliares.
    time.sleep(5.5)                         # >= 5 s para pacotes pendentes
    o.evento("teste_fim")
    o.encerrar_todos()
    for arq in os.listdir(pasta):           # remove arquivos auxiliares vazios
        caminho = os.path.join(pasta, arq)
        if arq.endswith((".err", ".retomar")) and os.path.getsize(caminho) == 0:
            os.remove(caminho)


# Roda os testes pedidos na linha de comando (ex.: T2 T4) ou todos.
def main():
    pedidos = [t.upper() for t in sys.argv[1:]] or list(TESTES)
    for t in pedidos:
        if t not in TESTES:
            sys.exit(f"teste desconhecido: {t} (opcoes: {', '.join(TESTES)})")
    for t in pedidos:
        executar(t)
    print("\nConcluido. Rode 'python analisar.py' para consolidar os resultados.")


if __name__ == "__main__":
    main()
