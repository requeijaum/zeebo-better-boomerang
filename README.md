# Zeebo Better Boomerang

Investigação de hardware e kit de captura para o receptor USB do controle **Zeebo Booomerang**
(`VID:PID = 15a2:0003`) no Linux. O projeto descobriu como ativar o acelerômetro pelo `hidraw`,
documentou o relatório de 10 bytes e reúne o aplicativo de captura guiada, o monitor ao vivo, as
capturas brutas e o relatório técnico.

*English summary:* Linux hidraw capture kit and hardware notes for the Zeebo Boomerang receiver.
A single 8-byte activation write enables the 10-byte accelerometer reports; see
[What we found](#o-que-descobrimos) and the [technical report](docs/RELATORIO-HID-BOOMERANG-2026-12-19.md).

## O que descobrimos

- O receptor enumera como HID (`15a2:0003`) e envia relatórios de **10 bytes a ~125 Hz**.
- Sem ativação, os bytes 0–6 ficam parados em `7f 7f 7f 7f 0b 7f 7f` e o Linux não expõe
  acelerômetro no evdev.
- O acelerômetro só começa a transmitir depois do relatório de saída de 7 bytes que os jogos
  mandam via `Rumble(0x300, 0x7800)`: `00 78 00 03 00 00 00`.
- Como o descritor não tem Report ID e o receptor não tem endpoint OUT, o `hidraw` do Linux trata
  o primeiro byte como Report ID. A escrita que funciona é de **8 bytes**:

  ```text
  00 00 78 00 03 00 00 00
  ```

  Uma única escrita ativa o stream; não é preciso reenviar a cada leitura.
- A escala medida do acelerômetro é **~45,3 contagens brutas por g** (magnitude mediana da
  gravidade na captura marcada). A estimativa inicial de ~60 vinda dos jogos foi corrigida.

### Relatório ativado de 10 bytes

| Byte | Conteúdo |
|---|---|
| 0, 1, 2 | Acelerômetro X, Y, Z (centro `0x80`; ~45,3 contagens/g) |
| 3 | Botões em lógica invertida (`0xff` solto) |
| 4 | Metadado de jogador/tipo (alterna entre pacotes) |
| 5, 6 | Metadados dependentes do tipo |
| 7 | Contador de sequência de 8 bits |
| 8 | Hat switch (nibble baixo) + botões 1–4 (nibble alto) |
| 9 | Botões 5–12 |

### Eixos e sinais medidos

Segurando como volante, na captura marcada `captures/axis-sign/capture.jsonl`:

| Posição | X | Y | Z |
|---|---:|---:|---:|
| Mesa, face para cima | 127 | 131 | 174 |
| Volante neutro | 114 | 169 | 136 |
| Esquerda | 166 | 145 | 137 |
| Direita | 81 | 115 | 141 |
| Frente | 128 | 121 | 173 |
| Trás | 126 | 124 | 88 |

- **X é o comprimento do Boomerang:** inclinar para a direita diminui X; para a esquerda aumenta.
- **Z é a normal da face:** inclinar para frente aumenta Z; para trás diminui.
- Em repouso de face para cima, a magnitude da gravidade é ~1 g (≈46 contagens).

## Estrutura do repositório

```text
.
├── README.md
├── app/                      # captura guiada, monitor ao vivo e utilitários (Python/Tkinter)
│   ├── boomerang_capture_gui.py
│   ├── capture_helper.py     # abre hidraw/evdev como root via pkexec e grava JSONL
│   ├── live_capture.py
│   ├── probe_output.py
│   ├── usb_control_probe.py
│   ├── verify_output.py
│   ├── run.sh
│   └── README.md             # como usar o aplicativo
├── captures/                 # evidências brutas (JSONL + status), explicadas em captures/README.md
├── docs/
│   └── RELATORIO-HID-BOOMERANG-2026-12-19.md
└── .gitignore
```

## Usando o aplicativo

Requisitos: Linux, Python 3 com Tkinter (`python3-tk`), `pkexec`/polkit com agente gráfico e o
receiver plugado. Não há dependências Python externas para o app principal.

Da raiz do repositório:

```bash
./app/run.sh
# ou
python3 app/boomerang_capture_gui.py
```

O app abre uma janela com:

- **Captura guiada:** roteiro cronometrado de 37 s (repouso, frente, trás, esquerda, direita,
  face para baixo, agitação e botões 1/2/HOME). O helper privilegiado abre `/dev/hidraw*` e
  `/dev/input/event*` via `pkexec`, envia a ativação e grava um JSONL por sessão em
  `captures/session-AAAAMMDD-HHMMSS/capture.jsonl`.
- **Monitor ao vivo:** mostra X/Y/Z, modelo 3D estimado pela gravidade, hat, botões e relatório
  bruto; grava em `captures/monitor-AAAAMMDD-HHMMSS/capture.jsonl`.

A senha de administrador é digitada apenas na janela do sistema; o app não pede nem armazena
senha. O `README` detalhado do app (formato JSONL, diagnóstico e arquitetura) está em
[`app/README.md`](app/README.md).

### Operação manual rápida (sem o app)

```bash
# ver o dispositivo e o nó
lsusb | grep 15a2:0003
ls -l /dev/hidraw*

# enviar a ativação como root (8 bytes: Report ID 0 + relatório de 7 bytes)
printf '\x00\x00\x78\x00\x03\x00\x00\x00' | pkexec tee /dev/hidraw1 >/dev/null
# depois leia /dev/hidraw1 com permissão de root (ex.: pkexec)
```

O helper do app e o script `live_capture.py` já fazem isso; o exemplo acima é só para depuração.

## Capturas e dados

As capturas brutas estão em [`captures/`](captures/README.md), com uma tabela explicando cada
sessão. Os JSONL têm uma linha de cabeçalho, linhas de dados (`hidraw`, `evdev`, `tx`) e um resumo
final. Exemplo de linha HID ativada:

```json
{"t":1.234,"src":"hidraw","len":10,"hex":"7d85bfff0b07be5a0000"}
```

- `captures/axis-sign/capture.jsonl` é a captura marcada com o botão 1 usada para os sinais dos
  eixos.
- `captures/output-probe-20261219-144339.jsonl` é a sonda que registrou a ativação bem-sucedida
  (o relatório de 8 bytes `0000780003000000`).
- Alguns arquivos de status/JSONL preservam os caminhos absolutos da máquina onde foram gravados;
  os scripts atuais usam caminhos relativos à raiz do repositório.

## Relação com o Zeebx

Esta investigação alimentou o suporte ao receptor Boomerang real no emulador
[ZeebxTeam/zeebx-emu](https://github.com/ZeebxTeam/zeebx-emu): leitura via hidraw, ativação,
escala de 45,3 contagens/g, filtro/histerese para calibração e a UI "Modo Boomerang Real". O PR
com a implementação está em
[requeijaum/zeebx-emu — real-boomerang-support](https://github.com/ZeebxTeam/zeebx-emu/pulls)
(link direto atualizado no PR).

## Relatório completo

O relatório técnico detalhado — enumeração USB, descritor HID de 91 bytes, metodologia,
capturas evdev/hidraw, correlação byte a byte e limitações — está em
[`docs/RELATORIO-HID-BOOMERANG-2026-12-19.md`](docs/RELATORIO-HID-BOOMERANG-2026-12-19.md).
