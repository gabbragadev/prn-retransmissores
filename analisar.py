#!/usr/bin/env python3
"""
Consolida os logs de resultados/T*/ em uma tabela e confere com o esperado.

    python analisar.py                     # gera resultados/tabela_resultados.{md,csv}
    python analisar.py --percurso T2 5     # reconstroi o percurso da leitura 5 no T2
"""

# Bibliotecas padrao; Counter e defaultdict facilitam contar eventos por no.
import argparse
import csv
import glob
import json
import os
from collections import Counter, defaultdict

# Pasta dos resultados e listas usadas na tabela: nos, retransmissores e motivos de descarte.
AQUI = os.path.dirname(os.path.abspath(__file__))
RESULTADOS = os.path.join(AQUI, "resultados")
NOS = ["S", "R1", "R2", "R3", "R4", "C"]
RELES = ["R1", "R2", "R3", "R4"]
MOTIVOS = ["descarte_duplicata", "descarte_ttl", "descarte_ttl_negativo",
           "erro_formato", "erro_remetente", "erro_destino"]


# Junta os .jsonl de todos os nos de um teste e ordena pelo horario:
# a linha do tempo completa do teste.
def carregar(teste):
    eventos = []
    for arq in glob.glob(os.path.join(RESULTADOS, teste, "*.jsonl")):
        with open(arq, encoding="utf-8") as f:
            eventos += [json.loads(l) for l in f if l.strip()]
    eventos.sort(key=lambda e: e["horario"])
    return eventos


# Conta tudo o que aconteceu num teste e monta o resumo usado na tabela.
def resumir(teste):
    ev = carregar(teste)
    if not ev:
        return None
    # por_no[no][acao] = quantas vezes aquela acao aconteceu naquele no.
    por_no = defaultdict(Counter)
    for e in ev:
        por_no[e["no"]][e["acao"]] += 1

    # Envio aceito pelo socket x recepcao confirmada no log do proximo no
    # Para cada envio_aceito de X para Y, procura em Y uma recepcao com remetente X e mesma sequencia.
    # Se nao acha, o pacote saiu mas nao chegou (ex.: enviado a um no desligado).
    recebidos = {(e["no"], e["remetente"], e["sequencia"]) for e in ev if e["acao"] == "recepcao"}
    sem_confirmacao = Counter()
    for e in ev:
        if e["acao"] == "envio_aceito" and (e["proximo"], e["no"], e["sequencia"]) not in recebidos:
            sem_confirmacao[e["no"]] += 1

    # Leituras salvas por C, leituras geradas por S e por qual retransmissor cada uma chegou primeiro.
    entregas = [e for e in ev if e["no"] == "C" and e["acao"] == "entrega_unica"]
    geradas = por_no["S"]["leitura_gerada"]
    seqs = sorted(e["sequencia"] for e in entregas)
    via = Counter(e["remetente"] for e in entregas)
    via_pos10 = Counter(e["remetente"] for e in entregas if e["sequencia"] > 10)
    # Envios aceitos por no (S, R1, R2, R3, R4).
    envios = {n: por_no[n]["envio_aceito"] for n in ["S"] + RELES}
    # Resumo do teste. Taxa de entrega = 100 x leituras unicas / leituras geradas (secao 9).
    r = dict(
        teste=teste,
        execucao=ev[0]["execucao"],
        geradas=geradas,
        unicas=len(entregas),
        duplicatas_C=por_no["C"]["duplicata"],
        taxa=(100.0 * len(entregas) / geradas) if geradas else None,
        envios=envios,
        envios_total=sum(envios.values()),
        envio_erro=sum(por_no[n]["envio_erro"] for n in NOS),
        sem_confirmacao=dict(sem_confirmacao),
        recepcoes={n: por_no[n]["recepcao"] for n in RELES + ["C"]},
        descartes={m: {n: por_no[n][m] for n in NOS if por_no[n][m]} for m in MOTIVOS},
        seqs=seqs,
        via=dict(via),
        via_pos10=dict(via_pos10),
        por_no=por_no,
    )
    r["checagens"] = checar(r)
    return r


# Lista do que o enunciado espera em cada teste; cada item vira OK ou nao na tabela.
def checar(r):
    """Compara com o esperado no enunciado. Retorna lista de (descricao, ok)."""
    t, d = r["teste"], r["descartes"]
    e, rec = r["envios"], r["recepcoes"]
    c = []
    if t == "T1":
        c += [("10 leituras unicas em C", r["unicas"] == 10),
              ("todas entregues por R2 (caminho superior)", r["via"] == {"R2": 10}),
              ("nenhuma duplicata", r["duplicatas_C"] == 0),
              ("S envia a R3 desligado sem recepcao confirmada", r["sem_confirmacao"].get("S", 0) == 10)]
    elif t == "T2":
        c += [("10 leituras unicas", r["unicas"] == 10),
              ("10 duplicatas em C", r["duplicatas_C"] == 10),
              ("cada retransmissor encaminha 10", all(e[n] == 10 for n in RELES)),
              ("S realiza 20 envios", e["S"] == 20),
              ("total de 60 envios na rede", r["envios_total"] == 60)]
    elif t == "T3":
        c += [("20 leituras unicas (100%)", r["unicas"] == 20),
              ("leituras 11-20 chegam por R4", r["via_pos10"] == {"R4": 10}),
              ("R1 so encaminha antes da falha (10)", e["R1"] == 10),
              ("10 envios de S a R1 sem recepcao", r["sem_confirmacao"].get("S", 0) == 10)]
    elif t == "T4":
        c += [("20 leituras unicas (100%)", r["unicas"] == 20),
              ("leituras 11-20 chegam por R4", r["via_pos10"] == {"R4": 10}),
              ("R1 continua tentando enviar a R2 (20 envios)", e["R1"] == 20),
              ("10 envios de R1 sem recepcao em R2", r["sem_confirmacao"].get("R1", 0) == 10)]
    elif t == "T5":
        c += [("so as leituras 1-10 chegam", r["seqs"] == list(range(1, 11))),
              ("taxa de entrega 50%", r["taxa"] == 50.0),
              ("R1 e R3 tentam enviar a nos desligados",
               r["sem_confirmacao"].get("R1", 0) == 10 and r["sem_confirmacao"].get("R3", 0) == 10)]
    elif t == "T6":
        c += [("nenhuma leitura chega a C", r["unicas"] == 0),
              ("R2 descarta 10 por TTL 0", d["descarte_ttl"].get("R2") == 10),
              ("R4 descarta 10 por TTL 0", d["descarte_ttl"].get("R4") == 10),
              ("C nao recebe nada", rec["C"] == 0)]
    elif t == "T7":
        c += [("R1 recebe 2 copias", rec["R1"] == 2),
              ("R1 encaminha 1", e["R1"] == 1),
              ("R1 descarta 1 por duplicata", d["descarte_duplicata"].get("R1") == 1),
              ("1 leitura entregue a C", r["unicas"] == 1)]
    elif t == "T8":
        c += [("R1 rejeita 4 pacotes por formato", d["erro_formato"].get("R1") == 4),
              ("R1 descarta TTL negativo", d["descarte_ttl_negativo"].get("R1") == 1),
              ("R1 rejeita destino errado", d["erro_destino"].get("R1") == 1),
              ("R1 rejeita porta desconhecida", d["erro_remetente"].get("R1") == 1),
              ("C rejeita S enviando direto", d["erro_remetente"].get("C") == 1),
              ("pacote valido final ainda e entregue", r["unicas"] == 1)]
    return c


# Transforma {"R1": 10, "R3": 10} em "R1=10, R3=10".
def fmt_dict(dd):
    return ", ".join(f"{k}={v}" for k, v in dd.items()) or "-"


# Monta cada linha da tabela em Markdown (para ler) e em CSV (para planilha).
def tabela(resumos):
    linhas_md = [
        "| Teste | Geradas | Únicas em C | Duplicatas em C | Taxa de entrega | Envios S/R1/R2/R3/R4 (total) | Envios sem recepção confirmada | Descartes | Conferência |",
        "|---|---|---|---|---|---|---|---|---|",
    ]
    linhas_csv = []
    for r in resumos:
        e = r["envios"]
        envios = f"{e['S']}/{e['R1']}/{e['R2']}/{e['R3']}/{e['R4']} ({r['envios_total']})"
        desc = "; ".join(f"{m}: {fmt_dict(v)}" for m, v in r["descartes"].items() if v) or "-"
        ok = sum(1 for _, b in r["checagens"] if b)
        conf = f"{ok}/{len(r['checagens'])} OK" if ok == len(r["checagens"]) else f"{ok}/{len(r['checagens'])} (ver detalhes)"
        taxa = f"{r['taxa']:.0f}%" if r["taxa"] is not None else "n/a"
        linhas_md.append(f"| {r['teste']} | {r['geradas']} | {r['unicas']} | {r['duplicatas_C']} | {taxa} | "
                         f"{envios} | {fmt_dict(r['sem_confirmacao'])} | {desc} | {conf} |")
        linhas_csv.append({
            "teste": r["teste"], "execucao": r["execucao"], "geradas": r["geradas"],
            "unicas_C": r["unicas"], "duplicatas_C": r["duplicatas_C"],
            "taxa_entrega_pct": "" if r["taxa"] is None else round(r["taxa"], 1),
            **{f"envios_{n}": e[n] for n in e}, "envios_total": r["envios_total"],
            "envio_erro": r["envio_erro"],
            "sem_confirmacao": fmt_dict(r["sem_confirmacao"]),
            **{m: sum(v.values()) for m, v in r["descartes"].items()},
            "entregas_por_ultimo_retransmissor": fmt_dict(r["via"]),
            "conferencia": conf,
        })
    return linhas_md, linhas_csv


# Mostra, em ordem de horario, todos os eventos de uma leitura em todos os nos (secao 10).
def percurso(teste, seq):
    ev = [e for e in carregar(teste) if e.get("sequencia") == seq and e["no"] != "orquestrador"]
    if not ev:
        print(f"Nenhum evento da leitura {seq} em {teste}.")
        return
    print(f"Percurso da leitura (S, {seq}) em {teste} - execucao {ev[0]['execucao']}\n")
    print(f"{'horario':<16} {'no':<3} {'acao':<20} {'remetente':<9} {'proximo':<7} ttl")
    for e in ev:
        print(f"{e['horario'][11:26]:<16} {e['no']:<3} {e['acao']:<20} "
              f"{e['remetente'] or '-':<9} {e['proximo'] or '-':<7} {e['ttl']}")


# Com --percurso mostra o caminho de uma leitura; sem argumentos gera a tabela de todos os testes.
def main():
    p = argparse.ArgumentParser()
    p.add_argument("--percurso", nargs=2, metavar=("TESTE", "SEQ"))
    a = p.parse_args()
    if a.percurso:
        percurso(a.percurso[0].upper(), int(a.percurso[1]))
        return

    # Resume cada pasta T* que existir em resultados/.
    testes = sorted(os.path.basename(d) for d in glob.glob(os.path.join(RESULTADOS, "T*")) if os.path.isdir(d))
    resumos = [r for r in (resumir(t) for t in testes) if r]
    md, linhas = tabela(resumos)

    # Lista de conferencia: cada checagem marcada [x] quando bate com o esperado.
    detalhes = ["", "## Conferência com o esperado no enunciado", ""]
    for r in resumos:
        detalhes.append(f"**{r['teste']}** (execução `{r['execucao']}`): entregas por último retransmissor: {fmt_dict(r['via'])}")
        for desc, ok in r["checagens"]:
            detalhes.append(f"- [{'x' if ok else ' '}] {desc}")
        detalhes.append("")

    # Grava tabela_resultados.md e tabela_resultados.csv e mostra o texto no terminal.
    texto = "# Resultados dos testes\n\n" + "\n".join(md) + "\n" + "\n".join(detalhes)
    with open(os.path.join(RESULTADOS, "tabela_resultados.md"), "w", encoding="utf-8") as f:
        f.write(texto)
    with open(os.path.join(RESULTADOS, "tabela_resultados.csv"), "w", newline="", encoding="utf-8") as f:
        campos = list(dict.fromkeys(k for l in linhas for k in l))
        w = csv.DictWriter(f, fieldnames=campos)
        w.writeheader()
        w.writerows(linhas)
    print(texto)


if __name__ == "__main__":
    main()
