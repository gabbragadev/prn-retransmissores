# PRN com quatro retransmissores (UDP)

Trabalho prático de Packet Radio Networks, Redes Móveis, Engenharia de Software, IFG Câmpus Inhumas, 2026/2.

Um sensor **S** envia leituras fictícias de temperatura ao coletor **C** por dois caminhos de três saltos cada, passando por quatro retransmissores. O sistema mantém os dois caminhos ativos, controla duplicatas, limita os saltos com TTL e registra o efeito de falhas.

```
            +----> R1 ----> R2 ----+
            |   (caminho superior) |
   S -------+                      +-----> C
            |   (caminho inferior) |
            +----> R3 ----> R4 ----+
```

## Requisitos

- Python 3.8 ou superior (testado com 3.13). Somente biblioteca padrão, sem dependências externas.
- Windows, Linux ou macOS. Os seis nós rodam no mesmo computador, em `127.0.0.1`.

## Conteúdo do repositório

```
prn.py                  código-fonte: um programa para os seis papéis (S, R1 a R4, C)
config.json             portas e vizinhos de cada nó
executar_testes.py      executa os testes T1 a T7 (e o extra T8)
analisar.py             gera a tabela de resultados e o percurso de uma leitura
resultados/
  T1/ ... T8/           logs de cada nó (.jsonl), leituras salvas por C (.csv) e eventos do teste
  tabela_resultados.md  tabela de resultados e conferência com o esperado (também em .csv)
```

| Item pedido no enunciado (seção 11) | Onde está |
|---|---|
| Código-fonte | `prn.py`, `executar_testes.py`, `analisar.py` |
| Configuração dos vizinhos e portas | `config.json` (tabela em [Portas e vizinhos](#portas-e-vizinhos)) |
| Dependências e versões | [Requisitos](#requisitos): só Python 3.8+, sem bibliotecas externas |
| Comandos completos | [Como executar](#como-executar) |
| Logs separados por teste | `resultados/T1/` a `resultados/T7/` |
| Leituras salvas | `resultados/T*/*_leituras_C.csv` |
| Tabela de resultados | `resultados/tabela_resultados.md` e [Resultados](#resultados) |

## Portas e vizinhos

| Nó | Porta | Recebe de | Envia para |
|---|---|---|---|
| S | 5000 | (gera a leitura) | R1 e R3 |
| R1 | 5001 | S | R2 |
| R2 | 5002 | R1 | C |
| R3 | 5003 | S | R4 |
| R4 | 5004 | R3 | C |
| C | 5005 | R2 e R4 | (nenhum) |

Cada nó usa a mesma porta fixa para enviar e receber. O remetente de cada salto é identificado pelo endereço e porta de origem do datagrama, comparados com a tabela acima.

## Pacote

JSON com exatamente estes campos:

```json
{"origem": "S", "destino": "C", "sequencia": 42, "ttl": 2, "temperatura_c": 27.4}
```

- O par `(origem, sequencia)` identifica a leitura. As duas cópias têm o mesmo identificador e a mesma temperatura.
- TTL inicial 3. O sensor envia cada cópia com TTL 2, R1/R3 encaminham com 1 e R2/R4 entregam com 0. C aceita TTL 0.

## Regras implementadas

**Sensor (S):** a cada 2 s gera uma temperatura, incrementa a sequência (começa em 1), monta o pacote com TTL 3 e envia uma cópia independente a R1 e outra a R3, ambas com TTL 2.

**Retransmissores (R1 a R4):** para cada datagrama recebido, na ordem:
1. remetente fora da tabela: `erro_remetente`;
2. JSON inválido, campo ausente/extra ou tipo errado: `erro_formato`;
3. destino diferente de C: `erro_destino`;
4. TTL negativo: `descarte_ttl_negativo`;
5. identificador já encaminhado: `descarte_duplicata`;
6. TTL 0: `descarte_ttl` (limite de saltos);
7. caso contrário, cria a cópia com TTL - 1 e envia ao próximo nó, registrando `envio_tentativa` e depois `envio_aceito` ou `envio_erro`. O identificador só é guardado como encaminhado depois que o socket aceita o envio. Erros são registrados e o nó continua recebendo.

**Coletor (C):** aplica as mesmas validações (remetente R2 ou R4), salva a primeira cópia de cada identificador no CSV (`entrega_unica`, com horário e último retransmissor) e registra as demais como `duplicata`.

## Como executar

### Todos os testes de uma vez

```bash
python executar_testes.py          # T1 a T8, cerca de 4 minutos
python analisar.py                 # gera resultados/tabela_resultados.md e .csv
```

Também é possível rodar só alguns: `python executar_testes.py T2 T4`.

Cada execução apaga a pasta do teste, gera um identificador novo (ex.: `T2_20261126-150608`, presente em todos os nomes de arquivo e em cada linha de log), inicia os receptores antes do sensor e, ao final, aguarda mais de 5 s antes de encerrá-los.

### Manualmente, um terminal por nó (para a demonstração)

Exemplo do T2. Inicie os receptores primeiro e o sensor por último:

```bash
python prn.py --papel C  --execucao demo --saida resultados/demo
python prn.py --papel R2 --execucao demo --saida resultados/demo
python prn.py --papel R4 --execucao demo --saida resultados/demo
python prn.py --papel R1 --execucao demo --saida resultados/demo
python prn.py --papel R3 --execucao demo --saida resultados/demo
python prn.py --papel S  --execucao demo --saida resultados/demo --leituras 10
```

Para demonstrar uma falha (T3/T4/T5), rode o sensor com pausa e, quando ele pausar, feche com Ctrl+C o terminal do nó a ser desligado e pressione ENTER no sensor:

```bash
python prn.py --papel S --execucao demo --saida resultados/demo --leituras 20 --pausa-apos 10
```

Opções do sensor: `--leituras N`, `--intervalo S`, `--ttl-inicial N` (T6 usa 2), `--pausa-apos N`, `--somente-para R1` e `--copias 2` (T7), `--semente N` (temperaturas reproduzíveis).

### Reconstruir o percurso de uma leitura

```bash
python analisar.py --percurso T2 5
```

Junta os logs de todos os nós e mostra, em ordem de horário, cada evento da leitura 5: geração em S, os dois envios, recepção e encaminhamento em R1/R3 e R2/R4, entrega única e duplicata em C.

## Testes

| Teste | Configuração | Evidência esperada |
|---|---|---|
| T1 | S, R1, R2 e C (10 leituras) | Entrega pelos três saltos do caminho superior |
| T2 | Seis nós (10 leituras) | Uma leitura salva por identificador, a outra cópia como duplicata |
| T3 | Desliga R1 na pausa após a leitura 10 (20 leituras) | Leituras 11 a 20 chegam por R3 e R4 |
| T4 | Desliga R2 na pausa (20 leituras) | R1 continua tentando enviar a R2; R3 e R4 mantêm as entregas |
| T5 | Desliga R2 e R4 na pausa (20 leituras) | Leituras 11 a 20 deixam de chegar a C |
| T6 | Seis nós com TTL inicial 2 (10 leituras) | R2 e R4 recebem TTL 0 e descartam |
| T7 | S, R1, R2 e C; S envia duas cópias idênticas a R1 | R1 encaminha uma e descarta a repetição |
| T8 (extra) | Pacotes inválidos injetados em R1 e C | Cada tipo de erro é registrado e o nó continua funcionando |

## Resultados

Saída de `python analisar.py` na execução incluída no repositório:

| Teste | Geradas | Únicas em C | Duplicatas em C | Taxa de entrega | Envios aceitos S/R1/R2/R3/R4 (total) | Envios sem recepção confirmada | Descartes |
|---|---|---|---|---|---|---|---|
| T1 | 10 | 10 | 0 | 100% | 20/10/10/0/0 (40) | S=10 (para R3 desligado) | - |
| T2 | 10 | 10 | 10 | 100% | 20/10/10/10/10 (60) | - | - |
| T3 | 20 | 20 | 10 | 100% | 40/10/10/20/20 (100) | S=10 (para R1 desligado) | - |
| T4 | 20 | 20 | 10 | 100% | 40/20/10/20/20 (110) | R1=10 (para R2 desligado) | - |
| T5 | 20 | 10 | 10 | 50% | 40/20/10/20/10 (100) | R1=10, R3=10 | - |
| T6 | 10 | 0 | 0 | 0% | 20/10/0/10/0 (40) | - | TTL: R2=10, R4=10 |
| T7 | 1 | 1 | 0 | 100% | 2/1/1/0/0 (4) | - | duplicata: R1=1 |
| T8 | (injeção) | 1 | 0 | n/a | 0/1/1/0/0 (2) | - | formato: 4, TTL negativo: 1, destino: 1, remetente: R1=1 e C=1 |

Taxa de entrega = 100 × leituras únicas entregues ÷ leituras geradas.

"Envios sem recepção confirmada" são envios que o socket aceitou (`envio_aceito`) mas que não aparecem como `recepcao` no log do próximo nó. UDP não confirma entrega: aceitar o envio só significa que o datagrama saiu, por isso a chegada é sempre conferida no log do receptor.

O T2 confere exatamente com o enunciado: 10 únicas, 10 duplicatas, 10 encaminhamentos por retransmissor (40 no total), 20 envios do sensor e 60 envios na rede.

## Interpretação

- **Como o salto alcança C:** S não tem C como vizinho. Cada retransmissor só fala com o próximo da tabela, e a leitura chega a C em três saltos, perdendo uma unidade de TTL a cada um.
- **Por que uma falha isolada preserva a entrega:** o sensor envia sempre pelos dois caminhos, que usam nós distintos. Se R1 ou R2 cai (T3, T4), a cópia do caminho inferior continua chegando e a taxa se mantém em 100%. Não há descoberta de rotas: a continuidade vem da redundância fixa.
- **Falhas que interrompem os dois caminhos:** qualquer combinação com um nó de cada caminho (R1 ou R2 junto com R3 ou R4), como no T5, ou a falha de S ou de C, que são pontos únicos.
- **Tráfego adicional:** com dois caminhos cada leitura gera 6 envios em vez de 3 (o dobro) e C recebe uma duplicata por leitura. No T2: 60 envios e 10 duplicatas para 10 leituras.
- **Ordem de chegada:** varia entre execuções (no T2 algumas leituras chegam primeiro por R2, outras por R4), porque os processos são escalonados pelo sistema operacional.

## Limitações da emulação

- Todos os nós rodam no mesmo computador via loopback. Alcance, interferência, colisão, atenuação e perda do rádio são abstraídos; a conectividade é dada apenas pela tabela de vizinhos.
- Sem confirmação (ACK) nem retransmissão automática, como pede o cenário básico. Um envio aceito pelo socket não garante a chegada.
- A "falha" de um nó é simulada encerrando o processo. No Linux, enviar UDP para uma porta fechada não gera erro no remetente, por isso aparece como `envio_aceito` sem recepção.
- A deduplicação guarda os identificadores em memória: reiniciar um nó apaga o histórico, por isso cada teste começa com todos os processos reiniciados.
- O remetente é identificado por IP e porta, que podem ser forjados; não há autenticação.

## Formato dos logs

Uma linha JSON por evento, em `resultados/<TESTE>/<execucao>_<no>.jsonl`:

```json
{"execucao": "T2_20261126-150608", "horario": "2026-11-26T15:06:17.549781", "no": "R1",
 "acao": "recepcao", "origem": "S", "sequencia": 5, "remetente": "S", "proximo": null, "ttl": 2}
```

Ações: `inicio`, `leitura_gerada`, `envio_tentativa`, `envio_aceito`, `envio_erro`, `recepcao`, `entrega_unica`, `duplicata`, `descarte_duplicata`, `descarte_ttl`, `descarte_ttl_negativo`, `erro_formato`, `erro_remetente`, `erro_destino`, `erro_recepcao`, `pausa`, `retomada`, `fim`. O orquestrador registra em `<execucao>_orquestrador.jsonl` quando cada nó foi iniciado, desligado e encerrado, e a interrupção durante a pausa.

## Agradecimento

Agradecemos ao professor Rogério pela disciplina de Redes Móveis e por todo o acompanhamento ao longo do semestre. Desejamos um feliz Natal e um próspero Ano Novo!

Gabriel Lucas Pereira Braga e Thays Marques Maciel
