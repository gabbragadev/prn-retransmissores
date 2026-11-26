# Resultados dos testes

| Teste | Geradas | Únicas em C | Duplicatas em C | Taxa de entrega | Envios S/R1/R2/R3/R4 (total) | Envios sem recepção confirmada | Descartes | Conferência |
|---|---|---|---|---|---|---|---|---|
| T1 | 10 | 10 | 0 | 100% | 20/10/10/0/0 (40) | S=10 | - | 4/4 OK |
| T2 | 10 | 10 | 10 | 100% | 20/10/10/10/10 (60) | - | - | 5/5 OK |
| T3 | 20 | 20 | 10 | 100% | 40/10/10/20/20 (100) | S=10 | - | 4/4 OK |
| T4 | 20 | 20 | 10 | 100% | 40/20/10/20/20 (110) | R1=10 | - | 4/4 OK |
| T5 | 20 | 10 | 10 | 50% | 40/20/10/20/10 (100) | R3=10, R1=10 | - | 3/3 OK |
| T6 | 10 | 0 | 0 | 0% | 20/10/0/10/0 (40) | - | descarte_ttl: R2=10, R4=10 | 4/4 OK |
| T7 | 1 | 1 | 0 | 100% | 2/1/1/0/0 (4) | - | descarte_duplicata: R1=1 | 4/4 OK |
| T8 | 0 | 1 | 0 | n/a | 0/1/1/0/0 (2) | - | descarte_ttl_negativo: R1=1; erro_formato: R1=4; erro_remetente: R1=1, C=1; erro_destino: R1=1 | 6/6 OK |

## Conferência com o esperado no enunciado

**T1** (execução `T1_20261126-150543`): entregas por último retransmissor: R2=10
- [x] 10 leituras unicas em C
- [x] todas entregues por R2 (caminho superior)
- [x] nenhuma duplicata
- [x] S envia a R3 desligado sem recepcao confirmada

**T2** (execução `T2_20261126-150608`): entregas por último retransmissor: R4=8, R2=2
- [x] 10 leituras unicas
- [x] 10 duplicatas em C
- [x] cada retransmissor encaminha 10
- [x] S realiza 20 envios
- [x] total de 60 envios na rede

**T3** (execução `T3_20261126-150633`): entregas por último retransmissor: R4=19, R2=1
- [x] 20 leituras unicas (100%)
- [x] leituras 11-20 chegam por R4
- [x] R1 so encaminha antes da falha (10)
- [x] 10 envios de S a R1 sem recepcao

**T4** (execução `T4_20261126-150719`): entregas por último retransmissor: R4=19, R2=1
- [x] 20 leituras unicas (100%)
- [x] leituras 11-20 chegam por R4
- [x] R1 continua tentando enviar a R2 (20 envios)
- [x] 10 envios de R1 sem recepcao em R2

**T5** (execução `T5_20261126-150806`): entregas por último retransmissor: R4=9, R2=1
- [x] so as leituras 1-10 chegam
- [x] taxa de entrega 50%
- [x] R1 e R3 tentam enviar a nos desligados

**T6** (execução `T6_20261126-150852`): entregas por último retransmissor: -
- [x] nenhuma leitura chega a C
- [x] R2 descarta 10 por TTL 0
- [x] R4 descarta 10 por TTL 0
- [x] C nao recebe nada

**T7** (execução `T7_20261126-150917`): entregas por último retransmissor: R2=1
- [x] R1 recebe 2 copias
- [x] R1 encaminha 1
- [x] R1 descarta 1 por duplicata
- [x] 1 leitura entregue a C

**T8** (execução `T8_20261126-150923`): entregas por último retransmissor: R2=1
- [x] R1 rejeita 4 pacotes por formato
- [x] R1 descarta TTL negativo
- [x] R1 rejeita destino errado
- [x] R1 rejeita porta desconhecida
- [x] C rejeita S enviando direto
- [x] pacote valido final ainda e entregue
