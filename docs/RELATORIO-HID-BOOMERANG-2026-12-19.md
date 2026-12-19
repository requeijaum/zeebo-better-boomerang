# Relatório: captura e investigação HID do receptor Zeebo Booomerang

**Data do relatório:** 2026-12-19 (America/Sao_Paulo, UTC-03)  
**Máquina de captura:** laptop Linux `6.19.5-x64v3-xanmod1`  
**Dispositivo:** receptor USB do controle Zeebo Booomerang, `VID:PID = 15a2:0003`  
**Escopo:** testar se o acelerômetro do Boomerang está disponível no Linux via evdev e via hidraw, sem criar submódulo e sem alterar os repositórios do emulador, do Zeebo LLE ou da SDK.

> **Atualização (2026-12-19, após novos testes):** o acelerômetro **funciona no Linux**, mas o receptor só o transmite depois de receber um relatório de saída de 7 bytes específico. O comando é o relatório `00 78 00 03 00 00 00` (campos `right=0x7800` e `left=0x0300`, little-endian), o mesmo que os jogos enviam via `Rumble(0x300, 0x7800)`. Como o descritor não usa Report ID e o receptor não tem endpoint OUT, o kernel cai no fallback de `hidraw` e trata o primeiro byte como Report ID; por isso, no Linux é preciso escrever **8 bytes**: `00 00 78 00 03 00 00 00` (Report ID 0 + os 7 bytes do relatório). Com isso, a captura `captures/output-probe-20261219-144339.jsonl` registrou 14.051 eventos evdev (ABS 0,1,2,3,4,5 e 40) e os bytes 0–6 do relatório passaram a variar. O controle foi testado no Zeebo Extreme Rolimã e funciona com movimento; logo o hardware está bom. As conclusões de "sem aceleração" abaixo valem para o estado **sem** o comando de ativação.
>
> Mapeamento confirmado no modo ativado (10 bytes):
>
> | Byte | Conteúdo |
> |---|---|
> | 0, 1, 2 | acelerômetro X, Y, Z (centro 0x80; ~45,3 unidades/g medidos — a estimativa inicial de ~60 foi corrigida depois; ver README). Observado: b0 120–134, b1 124–138, b2 163–191 (Z perto de 1 g, dentro da faixa de calibração 162–220 do CNK) |
> | 3 | botões em lógica invertida (0xff solto; 0xfd com o botão 2 pressionado, mesmo intervalo de `BTN_THUMB`) |
> | 4 | campo 5 do Zeebx: bit 0 jogador + tipo; alterna 0x01/0x02/0x04/0x06/0x08/0x0b (não é aceleração) |
> | 5, 6 | campos dependentes do tipo (dado do aparelho; não são aceleração) |
> | 7 | contador de sequência de 8 bits |
> | 8 | hat (nibble baixo) + botões 1–4 (nibble alto), duplicado para o gamepad HID |
> | 9 | botões 5–12 |
>
> Sinais confirmados na captura marcada com o botão 1 (`captures/axis-sign/capture.jsonl`), segurando como volante: neutro ≈ `(114, 169, 136)`; esquerda ≈ `(166, 145, 137)` (X sobe); direita ≈ `(81, 115, 141)` (X desce); frente ≈ `(128, 121, 173)` (Z sobe); trás ≈ `(126, 124, 88)` (Z desce); mesa ≈ `(127, 131, 174)`. Marcadores do botão 1 em 10,12 s, 18,32 s, 25,61 s e 32,20 s.

---

## 1. Resumo executivo

O receptor foi reconhecido pelo Linux como um gamepad HID da TecToy:

| Item | Valor observado |
|---|---|
| USB VID:PID | `15a2:0003` |
| Fabricante (USB) | `TecToy SA` |
| Produto (USB) | `Zeebo Booomerang` (o string contém “Booomerang” com três “o”) |
| Serial | `V2.0` |
| bcdDevice | `0.01` |
| Driver HID | `hid-generic` |
| Nó hidraw | `/dev/hidraw1` |
| Entrada Linux | `/dev/input/event12`, `/dev/input/js0` |
| Nome de entrada | `TecToy SA Zeebo Booomerang` |

Foram feitas capturas evdev, capturas brutas por hidraw e uma captura simultânea dos dois caminhos. A principal conclusão é:

1. **O Linux não está escondendo nem remapeando um acelerômetro.** O relatório HID bruto do receiver tem 10 bytes e os bytes 0–6 nunca variaram.
2. O byte 7 do relatório se comporta como um **contador de sequência** (incrementa 1 a cada aproximadamente 0,8 s, a 125 relatórios/s).
3. Os bytes 8–9 são hat e botões, e correspondem exatamente aos eventos evdev (`ABS_HAT0X/Y`, `BTN_TRIGGER`, `BTN_THUMB`, `BTN_BASE4`).
4. **Não foi observada aceleração variável em nenhum campo do relatório HID capturado sem ativação.** Portanto, sem o relatório de saída de ativação descrito na Atualização no topo, evdev não entrega aceleração: os dados não estão no relatório.
5. O formato descrito no Zeebx (`pacote_do_boomerang`) foi reconstruído a partir dos binários dos jogos; a própria documentação do Zeebx/Sonic diz que **nenhum aparelho real foi medido**. Este experimento mediu o hardware real no Linux e não encontrou os campos de aceleração no relatório normal.

---

## 2. Objetivo e perguntas investigadas

A pergunta inicial era: por que o acelerômetro do Boomerang não aparece no Linux? Havia duas hipóteses principais:

- **H1:** o kernel/Linux está associando os dados de aceleração a eixos errados, ou o evdev não os expõe por algum motivo.
- **H2:** o receptor não está enviando aceleração nos relatórios HID, ou os dados estão em um formato/canal que o Linux não interpreta.

Para separar as hipóteses, foram feitas capturas em três níveis:

1. evdev (`/dev/input/event12`), a visão decodificada pelo kernel;
2. hidraw (`/dev/hidraw1`), os bytes brutos do relatório USB HID;
3. captura simultânea dos dois, para correlacionar cada mudança de byte com o evento evdev correspondente.

Não foi criado nenhum submódulo e não foi modificado nenhum código-fonte dos projetos existentes.

---

## 3. Identificação USB e HID

### 3.1 Enumeração USB

Antes das capturas, o `lsusb` mostrou:

```text
Bus 003 Device 059: ID 15a2:0003 Freescale Semiconductor, Inc. Zeebo Booomerang
```

Depois de tentativas de acordar o controle, o dispositivo reapareceu como:

```text
Bus 003 Device 060: ID 15a2:0003 Freescale Semiconductor, Inc. Zeebo Booomerang
```

Os atributos sysfs confirmaram:

```text
idVendor: 15a2
idProduct: 0003
manufacturer: TecToy SA
product: Zeebo Booomerang
serial: V2.0
bcdDevice: 0001
```

A instância HID passou de `0003:15A2:0003.005E` para `0003:15A2:0003.005F`, e o nó de entrada continuou como `/dev/input/event12`. Houve, portanto, uma reenumeração observável do receptor durante a sessão.

### 3.2 Interface HID e endpoint

O descritor de dispositivo USB tem:

- 1 configuração;
- 1 interface;
- classe da interface: HID (`0x03`);
- 1 endpoint de entrada por interrupção (`0x81`, `bInterval = 8`).

O `bInterval = 8` em Full Speed corresponde a aproximadamente 8 ms, ou 125 relatórios por segundo. Isso bate com a taxa observada nas capturas hidraw.

### 3.3 Descritor de relatório HID

O descritor tem 91 bytes e foi lido pelo sysfs (`report_descriptor`):

```text
05 01 09 04 a1 01 09 01 a1 00 09 30 09 31 09 32
09 33 09 34 09 35 09 40 09 41 15 00 26 ff 00 75
08 95 08 81 02 c0 09 39 15 01 25 08 35 00 46 3b
01 65 14 75 04 95 01 81 02 05 09 19 01 29 0c 15
00 25 01 75 01 95 0c 81 02 a1 02 75 08 95 07 46
ff 00 26 ff 00 09 00 91 02 c0 c0
```

Resumo do descritor:

- Página de uso Generic Desktop, uso Joystick, coleção Application.
- 8 campos de entrada de 8 bits, usos `X, Y, Z, Rx, Ry, Rz, Vx, Vy`, faixa lógica 0..255.
- 1 campo Hat Switch de 4 bits, faixa 1..8, unidade em graus.
- 12 botões de 1 bit, página Button.
- 1 relatório de saída de 7 bytes, 8 bits cada, uso 0 (sem semântica declarada).

O tamanho do relatório de entrada é, portanto:

- 8 bytes dos eixos;
- mais 4 bits do hat + 12 bits dos botões = 16 bits = 2 bytes;
- total: **10 bytes**.

Todas as capturas hidraw confirmaram relatórios de exatamente 10 bytes.

---

## 4. Metodologia e arquivos de captura

Os scripts temporários ficaram em `~/.hermes/cache/scratch/`. As capturas também ficaram nesse diretório, fora dos repositórios. Neste repositório, os scripts consolidados estão em `app/` e as capturas publicadas em `captures/`.

### 4.1 Scripts usados

| Script | Função |
|---|---|
| `capture_zeebo_hid.py` | Leitura de `/dev/input/event12` (evdev), 45 s, saída JSONL. |
| `capture_zeebo_wake.py` | Segunda versão da leitura evdev, usada em capturas de 90 s e 45 s. |
| `capture_zeebo_hidraw.py` | Leitura bruta de `/dev/hidraw1`, usada em capturas de 20 s e 30 s. Executado via `pkexec` porque o nó é `0600 root:root`. |
| `capture_zeebo_dual.py` | Leitura simultânea de `/dev/hidraw1` e `/dev/input/event12`, 30 s. Executado via `pkexec`. |

O `pkexec` abriu o diálogo de autenticação do sistema (polkit/KDE) para a execução como root. Nenhuma senha foi registrada em script ou em arquivo de captura.

### 4.2 Arquivos gerados

| Arquivo | Duração | Conteúdo | Tamanho | SHA-256 (16 hex iniciais) |
|---|---:|---|---:|---|
| `zeebo-boomerang-input.jsonl` | 45 s | 69 eventos evdev | 5.165 B | `360e36c692ee5153` |
| `zeebo-boomerang-wake.jsonl` | 90 s | 8 eventos evdev | 740 B | `444d9629956c1d35` |
| `zeebo-boomerang-awake.jsonl` | 45 s | 0 eventos evdev | 166 B | `89f6f62c5d80f54e` |
| `zeebo-boomerang-evdev-2.jsonl` | 60 s | 81 eventos evdev | 6.015 B | `c46bde148ad5d32e` |
| `zeebo-boomerang-raw.jsonl` | 20 s | 2.500 relatórios hidraw | 133.577 B | `47358f891f5e8c29` |
| `zeebo-boomerang-raw-2.jsonl` | 30 s | 3.750 relatórios hidraw | 200.941 B | `9198246d7a92fb4f` |
| `zeebo-boomerang-dual.jsonl` | 30 s | 3.750 relatórios hidraw + 114 eventos evdev | 230.160 B | `1f3994632432eb12` |

Diretório temporário da investigação (fora do repositório); as capturas publicadas estão em `captures/`.

```text
~/.hermes/cache/scratch/
```

---

## 5. Resultados das capturas evdev

### 5.1 Captura inicial — `zeebo-boomerang-input.jsonl`

Foram registrados 69 eventos em 45 s:

- `ABS`: 20 eventos;
- `SYN`: 29 eventos;
- `MSC`: 10 eventos;
- `KEY`: 10 eventos.

Tipos de evento observados:

| Tipo | Código | Valores observados | Significado no Linux |
|---|---:|---|---|
| KEY | 288 | 1 e 0, duas vezes cada | `BTN_TRIGGER` / `BTN_JOYSTICK` |
| KEY | 289 | 1 e 0, duas vezes cada | `BTN_THUMB` |
| KEY | 297 | 1 e 0, uma vez cada | `BTN_BASE4` |
| ABS | 16 | -1, 0, 1 | `ABS_HAT0X` |
| ABS | 17 | -1, 0, 1 | `ABS_HAT0Y` |
| MSC | 4 | `0x90001`, `0x90002`, `0x9000a` | `MSC_SCAN` de Button 1, 2 e 10 |
| SYN | 0 | 0 | sincronização |

Não houve eventos evdev dos eixos `ABS_X`, `ABS_Y`, `ABS_Z`, `ABS_RX`, `ABS_RY`, `ABS_RZ` ou `ABS_MISC` nessa captura; o kernel só entrega eventos quando o valor muda, e os eixos estavam fixos.

### 5.2 Captura de 90 s após “acordar” — `zeebo-boomerang-wake.jsonl`

Foram registrados apenas 8 eventos, todos no início da captura (t ≈ 0,06 s):

```text
ABS_X = 127
ABS_Y = 127
ABS_Z = 127
ABS_RX = 127
ABS_RY = 11
ABS_RZ = 127
ABS_MISC = 127
SYN
```

Não houve eventos posteriores durante os 90 s. Esses valores são o estado inicial/atual dos eixos; não representam movimento.

### 5.3 Captura de 45 s — `zeebo-boomerang-awake.jsonl`

Nenhum evento evdev foi registrado. Isso é compatível com ausência de mudanças de estado, não com prova de que o receptor não estava enviando relatórios.

### 5.4 Captura de 60 s — `zeebo-boomerang-evdev-2.jsonl`

Foram registrados 81 eventos:

- `ABS`: 18 eventos, todos do hat (`ABS_HAT0X`/`ABS_HAT0Y`);
- `KEY`: 16 eventos;
- `MSC`: 16 eventos;
- `SYN`: 31 eventos.

Pressionamentos observados:

| Código KEY | Nome Linux | Pressionamentos |
|---:|---|---:|
| 288 | `BTN_TRIGGER` / `BTN_JOYSTICK` | 4 |
| 289 | `BTN_THUMB` | 3 |
| 297 | `BTN_BASE4` | 1 |

Os `MSC_SCAN` associados foram `0x90001`, `0x90002` e `0x9000a`, ou seja, usos HID Button 1, Button 2 e Button 10.

### 5.5 Estado dos eixos lido por ioctl

A leitura de `EVIOCGABS` em `/dev/input/event12` mostrou:

```text
ABS_X      min=0 max=255 valor=127
ABS_Y      min=0 max=255 valor=127
ABS_Z      min=0 max=255 valor=127
ABS_RX     min=0 max=255 valor=127
ABS_RY     min=0 max=255 valor=11
ABS_RZ     min=0 max=255 valor=127
ABS_HAT0X  min=-1 max=1   valor=0
ABS_HAT0Y  min=-1 max=1   valor=0
ABS_MISC   min=0 max=255  valor=127
```

O nó de entrada tem `PROP=0`, ou seja, **não** está marcado com `INPUT_PROP_ACCELEROMETER`.

---

## 6. Resultados das capturas hidraw

O nó `/dev/hidraw1` aponta para a mesma instância HID do receiver:

```text
/sys/class/hidraw/hidraw1 -> .../3-1:1.0/0003:15A2:0003.005F
```

### 6.1 Captura bruta de 20 s — `zeebo-boomerang-raw.jsonl`

- 2.500 relatórios;
- todos com 10 bytes;
- taxa medida: 125 relatórios/s;
- 26 relatórios distintos;
- bytes 0–6 fixos em `7f 7f 7f 7f 0b 7f 7f`;
- byte 7 andou de `0x20` a `0x39`;
- bytes 8 e 9 ficaram em `0x00`.

### 6.2 Captura bruta de 30 s — `zeebo-boomerang-raw-2.jsonl`

- 3.750 relatórios;
- todos com 10 bytes;
- taxa medida: 125 relatórios/s;
- 39 relatórios distintos;
- bytes 0–6 continuaram fixos;
- byte 7 andou de `0x6e` a `0x94`;
- bytes 8 e 9 continuaram em `0x00`.

### 6.3 Captura simultânea de 30 s — `zeebo-boomerang-dual.jsonl`

Esta é a captura mais importante, porque registra evdev e hidraw no mesmo intervalo:

- 3.750 relatórios hidraw;
- 114 eventos evdev;
- 58 estados hidraw distintos;
- bytes 0–6: um único valor cada;
- byte 7: 38 valores (`0xc0` a `0xe5`);
- byte 8: 10 valores (`0x00` a `0x30`);
- byte 9: 2 valores (`0x00` e `0x20`).

Eventos evdev nessa captura:

| Tipo | Contagem |
|---|---:|
| SYN | 44 |
| MSC_SCAN `0x90001` (Button 1) | 12 |
| MSC_SCAN `0x90002` (Button 2) | 4 |
| MSC_SCAN `0x9000a` (Button 10) | 6 |
| `BTN_TRIGGER` (288) press/release | 6/6 |
| `BTN_THUMB` (289) press/release | 2/2 |
| `BTN_BASE4` (297) press/release | 3/3 |
| `ABS_HAT0X` -1 / 0 / 1 | 4 / 7 / 3 |
| `ABS_HAT0Y` -1 / 0 / 1 | 5 / 6 / 1 |
| ABS em geral | 26 |
| KEY em geral | 22 |

A soma das categorias (44 SYN + 22 MSC + 22 KEY + 26 ABS) totaliza 114 eventos evdev. Os números de eventos KEY incluem os códigos 288/289/297.

### 6.4 Layout observado do relatório de 10 bytes

| Byte | Uso HID declarado | Comportamento observado |
|---:|---|---|
| 0 | X | sempre `0x7f` |
| 1 | Y | sempre `0x7f` |
| 2 | Z | sempre `0x7f` |
| 3 | Rx | sempre `0x7f` |
| 4 | Ry | sempre `0x0b` (11 decimal) |
| 5 | Rz | sempre `0x7f` |
| 6 | Vx | sempre `0x7f` |
| 7 | Vy | contador: incrementa 1 a cada ~0,8 s |
| 8 | Hat (4 bits) + Button 1..4 (4 bits) | muda com hat e botões 1–4 |
| 9 | Button 5..12 | muda com botões 5–12 |

Observação importante: o byte 7, declarado como `Vy`, é o único que varia continuamente e não tem relação com botões ou inclinação; ele incrementa de forma monotônica. O comportamento é de contador, não de eixo analógico. O `ABS_MISC` lido tem valor 127, igual ao byte 6; nos eventos evdev não apareceu nenhum evento que acompanhasse as mudanças do byte 7.

### 6.5 Correlação byte a byte com evdev (exemplos reais)

Trechos da captura dual:

```text
tempo  relatório hidraw (10 bytes)    evento evdev correspondente
21.628 7f 7f 7f 7f 0b 7f 7f db 10 00  KEY 288 = 1  (Button 1)
21.692 7f 7f 7f 7f 0b 7f 7f db 30 00  KEY 289 = 1  (Button 2; byte 8 = 0x30)
22.668 7f 7f 7f 7f 0b 7f 7f dc 01 00  ABS_HAT0Y = -1 (hat para cima)
22.796 7f 7f 7f 7f 0b 7f 7f dc 02 00  ABS_HAT0X = 1  (hat cima-direita)
26.508 7f 7f 7f 7f 0b 7f 7f e1 00 20  KEY 297 = 1  (Button 10; byte 9 = 0x20)
```

Mapa observado:

- nibble baixo do byte 8 = estado do hat:
  - `0` = neutro;
  - `1` = cima;
  - `2` = cima-direita;
  - `3` = direita;
  - `4` = baixo-direita;
  - `5` = baixo;
  - `6` = baixo-esquerda;
  - `7` = esquerda;
  - `8` = cima-esquerda.
- nibble alto do byte 8 = botões 1–4:
  - `0x10` = botão 1;
  - `0x20` = botão 2;
  - `0x30` = botões 1 e 2 simultâneos.
- byte 9 = botões 5–12:
  - botão 10 = bit 5 = `0x20`.

Esses valores coincidem com os códigos evdev (`ABS_HAT0X/Y`, `BTN_TRIGGER`, `BTN_THUMB`, `BTN_BASE4`) e com os `MSC_SCAN` (`0x90001`, `0x90002`, `0x9000a`).

---

## 7. Interpretação: onde está (ou não está) o acelerômetro

### 7.1 O que está descartado

- **Não é o evdev escondendo eventos.** Os bytes brutos que mudam são exatamente os que aparecem no evdev (hat e botões).
- **Não é o kernel trocando o acelerômetro de eixo.** Todos os 8 campos de eixo do relatório foram observados no hidraw. Os bytes 0–6 não mudam; o byte 7 é um contador.
- **Não é o `hidraw` lendo outro dispositivo.** `/dev/hidraw1` está ligado à mesma instância HID `0003:15A2:0003.005F` que gera `/dev/input/event12`.

### 7.2 O que o relatório nos diz

Com o receiver neste estado, o relatório HID de entrada contém:

- estado fixo/neutro nos campos de eixo (0x7f; Ry = 0x0b);
- um contador de 8 bits no byte 7;
- hat e 12 botões nos bytes 8–9.

Não há aceleração variável. Portanto, se o receptor realmente tem um acelerômetro funcional, os dados não estão sendo enviados por esse relatório HID padrão, ou dependem de alguma inicialização/modo que não foi ativado no Linux.

### 7.3 Hipóteses para a ausência de aceleração

1. **Relatório de saída / comando de inicialização.** O descritor declara um relatório de saída de 7 bytes. A documentação do Zeebx diz que a entrada do Boomerang no cfg do console tem um relatório de saída de vibração e que o jogo, na partida, manda um comando via `Rumble` (`0x2000|…`, `0x300`) e espera o contador mudar. Não foi enviado nenhum relatório de saída neste experimento, porque os 7 bytes exatos não estavam disponíveis nos cfgs do simulador SDK consultados. É possível que o acelerômetro só comece a ser transmitido depois desse comando, mas isso não foi testado.
2. **Controle/receiver sem aceleração funcional ou em modo errado.** Os botões e o direcional funcionam, então o enlace de rádio e a parte digital do controle respondem. O sensor de aceleração pode estar sem funcionar, ou o controle pode estar em um estado/modo que não envia movimento.
3. **Formato proprietário dependente do driver do console.** O console pode usar um caminho de firmware/driver específico para `15A2:0003` que não corresponde ao que o `hid-generic` do Linux expõe. O `hidraw` mostrou o relatório USB bruto; se o console obtém aceleração, teria que ser por um comando/modo diferente, já que o relatório observado no Linux não contém aceleração.

---

## 8. Confronto com o Zeebx e com a SDK BREW

### 8.1 Zeebx

O Zeebx emula o Boomerang com um pacote sintético de `AEEHIDPositionInfo` (25 palavras de 32 bits: `bRelativeAxes` + 24 inteiros), definido em `src/machine/hid.rs`:

- campos 1, 2 e 3: acelerômetro X, Y, Z (um byte por eixo, centro `0x80`, 60 por g);
- campo 4: botões em lógica invertida (bit 0 = botão 1, bit 1 = botão 2, bit 2 = HOME, bits 3–6 = direcional);
- campo 5: bit 0 = jogador, restante = tipo (0 = desconectado);
- campo 8: contador de 8 bits.

O período do pacote emulado é `BOOMERANG_PERIODO_US = 10_000` (100 Hz) e o comentário de `src/machine/mod.rs` diz que o receptor manda 100 relatórios por segundo.

Na captura real, o receptor enviou **125 relatórios por segundo** (3.750 em 30 s), compatível com o `bInterval = 8` do endpoint. Isso não invalida a emulação, mas mostra que o número de 100 Hz é uma escolha/documentação do emulador e não a taxa medida do hardware.

O Zeebx também tem um caso especial em `GetAxesInfo` para Boomerang:

```text
boomerang: [0x0106c4d0, 0x0106c4d1, 0x0106c4cf, 0x0106c4ce]
controle:  [0x0106c4d0, 0x0106c4d1, 0x0106c4ce, 0x0106c4cf]
```

Isto é, para o Boomerang, Z e RZ aparecem trocados em relação ao controle comum. Isso está documentado no próprio código e no `hid_devices.cfg` do simulador. Mas o Zeebx **não lê o relatório do receptor real**: ele sintetiza o pacote a partir de `Session::set_port_motion`, que recebe a aceleração de outro controle (Wii Remote, Pro Controller, DualShock etc.) ou de um roteiro `--movimento=...`. O detector de sensores do Zeebx exige `INPUT_PROP_ACCELEROMETER`; como o nó do receiver tem `PROP=0`, ele não seria reconhecido como sensor pelo caminho atual.

A documentação do Zeebx (`docs/implementacao/20-boomerang-e-wii-remote.md`) é explícita:

> Nada disto veio de documentação: o formato do relatório foi lido no código do Zeebo Sports Queimada (`dodgeball.mod`) e conferido no Crash Nitro Kart 3D (`cnk2.mod`).

E o documento do port de Sonic Adventure para o Zeebo (`sonic-adventure-zeebo/ports/zeebo/docs/boomerang.md`) diz:

> O formato foi lido de `zeebx-v060/src/machine/hid.rs` (`boomerang_packet`), que o reconstruiu a partir dos jogos. **Nenhum aparelho real foi medido.**

Portanto, o formato do pacote do Boomerang no Zeebx é uma reconstrução a partir dos jogos, não uma medição do hardware. A ausência de aceleração no relatório HID real é uma informação nova e relevante para essa lacuna.

### 8.2 SDK BREW / Zeebo

Os headers da SDK BREW/Zeebo usados nesta investigação:

- `AEEIHID.h`: interface `IHID` com `GetConnectedDevices`, `CreateDevice`, `GetDeviceInfo`, `GetNextConnectEvent`, etc.
- `AEEIHIDDevice.h`: interface `IHIDDevice` e `AEEHIDPositionInfo` (campos `nX`, `nY`, `nZ`, `nRx`, `nRy`, `nRz`, `nVX`, ...). A struct tem campos separados para posição, velocidade e aceleração (`nAX`, `nAY`, `nAZ`, ...).
- `AEEHIDDevice_Joystick.h`: UIDs do joystick (`AEEUID_HID_Joystick_Device = 0x0106c3fd`, botões `0x0106c3fe`..`0x0106c40d`, eixos `0x0106c4ce`..`0x0106c4d1`, etc.).

O `hid_devices.cfg` do simulador SDK contém a entrada:

```text
#Zeebo Accelerometer Controller
VID:0x15A2:PID:0x0003
BUTTON:0:0x0106C40B
BUTTON:1:0x0106C40A
BUTTON:2:0x0106C40D
BUTTON:3:0x0106C40C
BUTTON:4:0x0106C408
BUTTON:5:0x0106C407
BUTTON:6:0x0106C406
BUTTON:7:0x0106C409
BUTTON:8:0x0106C403
BUTTON:9:0x0106C402
BUTTON:10:0x0106C404
BUTTON:11:0x0106C405
AXIS:X:0x0106C4D0
AXIS:Y:0x0106C4D1
AXIS:Z:0x0106C4CF
AXIS:RZ:0x0106C4CE
```

Essa entrada tem 12 botões e 4 eixos, com Z/RZ trocados. Ela **não** define quais bytes do relatório HID carregam a aceleração, nem tem um campo de aceleração. Além disso, o projeto `zeebo-more-controllers` classifica os dois cfgs de referência (simulador SDK e rootfs do zeemu) como não confirmados em console real.

Conclusão da comparação: a SDK descreve a API e a struct, mas não documenta o protocolo de aceleração do Boomerang. O Zeebx preenche essa lacuna com uma reconstrução dos jogos. O hardware real, no Linux, não está enviando os campos de aceleração no relatório padrão.

---

## 9. Limitações e o que ainda falta

1. **Não foi enviado nenhum relatório de saída de 7 bytes.** O descritor HID expõe esse relatório, e a documentação do Zeebx menciona um comando de `Rumble` do jogo, mas os bytes exatos não estavam disponíveis nos arquivos consultados. Sem esse teste, não é possível afirmar se o acelerômetro depende de inicialização.
2. **Não houve captura no console Zeebo real.** O comportamento do firmware/driver do console com o `15A2:0003` pode diferir do `hid-generic` do Linux.
3. **Não foi testado outro controle Boomerang/receiver.** Um segundo controle ou um receiver conhecido-bom separaria “unidade com sensor defeituoso” de “protocolo não implementado no Linux”.
4. **Não foi testado o driver do Windows fornecido junto com o console.** Se houver um driver USB específico, ele pode inicializar o receiver de outra forma.
5. **A identificação de byte 7 como contador é inferida pelo comportamento** (incremento monotônico a cada ~0,8 s, independente de botões e hat). O valor é consistente com um contador de sequência, mas não foi possível confirmar a semântica oficial sem documentação do fabricante.
6. **A taxa de relatórios do hardware é 125 Hz; o Zeebx usa 100 Hz como período de pacote emulado.** A diferença não afeta a conclusão sobre a aceleração, mas merece registro.

### Próximos testes sugeridos

- Enviar ao `/dev/hidraw1` o relatório de saída de 7 bytes usado pelo console (obter os bytes do `hid_devices.original.cfg` do console ou capturar o tráfego USB de um Zeebo real) e repetir a captura bruta durante inclinação.
- Testar outro controle Boomerang com o mesmo receiver.
- Se possível, comparar com uma captura de um console Zeebo real usando o mesmo receptor.

---

## 10. Auditoria de consistência deste relatório

Itens verificados antes de fechar este documento:

- [x] O nome de entrada do kernel foi conferido como `TecToy SA Zeebo Booomerang`; o produto USB aparece como `Zeebo Booomerang`.
- [x] `lsusb` confirma `15a2:0003`; `usbhid-dump` e `lsusb -v` foram usados; o `usbhid-dump` não conseguiu abrir o nó USB sem permissão de root, e o descritor HID foi obtido pelo sysfs.
- [x] O descritor HID tem 91 bytes e declara 8 eixos de 8 bits, hat de 4 bits, 12 botões de 1 bit e relatório de saída de 7 bytes.
- [x] O comprimento de 10 bytes do relatório de entrada foi conferido em todas as capturas hidraw.
- [x] O código evdev 297 foi conferido no header do kernel: é `BTN_BASE4` (`0x129`), não `BTN_TOP`. Correção aplicada em relação a uma anotação inicial.
- [x] `BTN_TRIGGER` = 288 (`0x120`), `BTN_THUMB` = 289 (`0x121`), `BTN_BASE4` = 297 (`0x129`).
- [x] O `MSC_SCAN` `0x9000a` corresponde a Button 10 da página Button; o byte 9 observado como `0x20` corresponde ao bit 5 (Button 10).
- [x] O byte 7 foi descrito como “contador por comportamento observado”, não como fato documentado.
- [x] A afirmação “Zeebx não mediu hardware real” foi conferida em `docs/implementacao/20-boomerang-e-wii-remote.md` e em `sonic-adventure-zeebo/ports/zeebo/docs/boomerang.md`.
- [x] A existência de um relatório de saída de 7 bytes foi conferida no descritor HID; os bytes exatos não foram usados nem inventados.
- [x] Nenhum arquivo de repositório foi alterado durante a investigação; os arquivos de captura e scripts estão em `~/.hermes/cache/scratch/`.

---

## Anexo A — Arquivos e caminhos consultados

Código e documentação:

- `~/projects/zeebx-emu/src/machine/hid.rs` — `pacote_do_boomerang`, `GetAxesInfo`, tratamento de `GetPositionState`.
- `~/projects/zeebx-emu/src/machine/mod.rs` — constantes `BOOMERANG_VENDOR_ID = 0x15a2`, `BOOMERANG_PRODUCT_ID = 0x0003`, `BOOMERANG_PERIODO_US = 10_000`.
- `~/projects/zeebx-emu/src/input/bindings.rs` — `Aparelho::Boomerang` e comentários sobre reconhecimento por VID/PID.
- `~/projects/zeebx-emu/src/input/sensores.rs` — detecção de sensores por `INPUT_PROP_ACCELEROMETER`.
- `~/projects/zeebx-emu/docs/implementacao/20-boomerang-e-wii-remote.md` — formato reconstruído dos jogos; nenhuma medição real.
- `~/projects/sonic-adventure-zeebo/ports/zeebo/docs/boomerang.md` — aviso explícito de que nenhum aparelho real foi medido.
- `~/projects/zeebo_demoscene/vendor/inc/AEEIHID.h` — interface IHID.
- `~/projects/zeebo_demoscene/vendor/inc/AEEIHIDDevice.h` — `AEEHIDPositionInfo` e IHIDDevice.
- `~/projects/zeebo_demoscene/vendor/inc/AEEHIDDevice_Joystick.h` — UIDs de botões e eixos.
- `~/projects/zeebo-more-controllers/data/hid_devices_cfg/zeebo-sdk-simulator.cfg` — entrada `15A2:0003` do simulador.
- `/usr/include/linux/input-event-codes.h` — nomes dos códigos KEY/ABS.

Capturas:

- `~/.hermes/cache/scratch/zeebo-boomerang-input.jsonl`
- `~/.hermes/cache/scratch/zeebo-boomerang-wake.jsonl`
- `~/.hermes/cache/scratch/zeebo-boomerang-awake.jsonl`
- `~/.hermes/cache/scratch/zeebo-boomerang-evdev-2.jsonl`
- `~/.hermes/cache/scratch/zeebo-boomerang-raw.jsonl`
- `~/.hermes/cache/scratch/zeebo-boomerang-raw-2.jsonl`
- `~/.hermes/cache/scratch/zeebo-boomerang-dual.jsonl`

Scripts:

- `~/.hermes/cache/scratch/capture_zeebo_hid.py`
- `~/.hermes/cache/scratch/capture_zeebo_wake.py`
- `~/.hermes/cache/scratch/capture_zeebo_hidraw.py`
- `~/.hermes/cache/scratch/capture_zeebo_dual.py`

---

## Anexo B — Descritor HID completo

```text
05 01 09 04 a1 01 09 01 a1 00 09 30 09 31 09 32
09 33 09 34 09 35 09 40 09 41 15 00 26 ff 00 75
08 95 08 81 02 c0 09 39 15 01 25 08 35 00 46 3b
01 65 14 75 04 95 01 81 02 05 09 19 01 29 0c 15
00 25 01 75 01 95 0c 81 02 a1 02 75 08 95 07 46
ff 00 26 ff 00 09 00 91 02 c0 c0
```

---

## Anexo C — Resumo de uma linha do resultado

> **Nota:** este anexo registra a conclusão inicial, antes da descoberta do relatório de ativação. O resultado final está na Atualização no topo e no README: com o relatório de ativação de 8 bytes, o acelerômetro funciona.

**O receiver `15a2:0003` envia um relatório HID de 10 bytes a 125 Hz com eixos fixos (`7f 7f 7f 7f 0b 7f 7f`), contador no byte 7 e hat/botões nos bytes 8–9; não há aceleração variável nesse relatório, o Linux não a está perdendo e o próximo passo é testar o relatório de saída de 7 bytes ou outro controle.**
