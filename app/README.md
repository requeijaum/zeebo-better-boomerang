# Zeebo Boomerang — Captura Guiada

Aplicativo Tkinter simples para obter capturas guiadas do receiver USB do Boomerang
(`VID:PID = 15a2:0003`): grava relatórios HID brutos (`/dev/hidraw*`) e eventos Linux
(`/dev/input/event*`) no mesmo arquivo JSONL enquanto mostra um roteiro cronometrado de
repouso, inclinação, rotação e botões.

## Requisitos

- Linux com Python 3 e Tkinter (`python3-tk`).
- Um agente polkit gráfico (`pkexec`) para autorizar a leitura de `/dev/hidraw*`.
- Receiver Zeebo Booomerang plugado (`15a2:0003`).

Não usa bibliotecas externas, não cria submódulo e não altera nenhum driver ou regra udev.

## Executar

Da raiz do repositório:

```bash
python3 app/boomerang_capture_gui.py
```

ou:

```bash
./app/run.sh
```

## Como usar

1. Clique em **Iniciar captura guiada**.
2. Vai aparecer a janela de autenticação do sistema (polkit/pkexec). A senha é digitada
   somente nessa janela; o app não pede nem armazena senha.
3. Depois que o `/dev/hidraw` for aberto, o app mostra o pré-roteiro de 5 s:
   pressione 1, depois 2, depois HOME para acordar o controle.
   Ao iniciar a captura, o helper envia ao receiver o relatório de saída de ativação
   (`00 78 00 03 00 00 00`, precedido do Report ID `00` exigido pelo kernel), o mesmo
   comando que os jogos do Zeebo mandam via `Rumble(0x300, 0x7800)`. Sem ele o receiver
   não transmite o acelerômetro.
4. Siga as 9 etapas cronometradas:
   - parado, face para cima;
   - inclinar para frente, para trás, para a esquerda e para a direita;
   - virar de face para baixo;
   - agitar suavemente;
   - pressionar e soltar 1, 2 e HOME;
   - fim.
5. No final o app mostra o resumo (quantidade de relatórios HID, eventos evdev e quais
   bytes do relatório variaram) e o caminho do arquivo salvo.

A captura é salva em:

```text
captures/session-AAAAMMDD-HHMMSS/capture.jsonl
```

(o caminho é relativo à raiz do repositório).

A pasta `control/` dentro da sessão contém os arquivos de coordenação (`start`, `stop`,
`status.json`) usados entre a GUI (usuário) e o helper (root). Eles são temporários, mas
ficam no diretório para depuração.

## Monitor ao vivo

O botão **Monitor ao vivo** abre uma janela que mostra em tempo real:

- X, Y e Z do acelerômetro (byte bruto e valor aproximado em g, com barras);
- modelo 3D estilizado do Boomerang acompanhando a orientação estimada pela gravidade;
- botões pressionados (1–12, com o botão 10 rotulado HOME);
- direcional (hat 0–8);
- relatório bruto de 10 bytes e o contador de relatórios/eventos.

O monitor grava a sessão continuamente em
`captures/monitor-AAAAMMDD-HHMMSS/capture.jsonl`, usando o mesmo helper e enviando o
relatório de ativação do acelerômetro. Use **Parar monitor** para encerrar e **Fechar**
para fechar a janela; a captura guiada fica desabilitada enquanto o monitor está ativo.

Com o controle de cara para cima na mesa, a rotina de calibração (ligar segurando 1+2)
pode ser executada enquanto o monitor está aberto; os dados ficam no mesmo `capture.jsonl`
para análise posterior. A orientação do modelo 3D é estimada só pela gravidade (o
acelerômetro não fornece yaw).

## Arquitetura

```text
boomerang_capture_gui.py   GUI, detecção sysfs, roteiro, resumo, monitor (usuário)
capture_helper.py          abre hidraw/evdev, grava JSONL (root via pkexec)
```

A GUI localiza o dispositivo por sysfs:

- `/sys/class/hidraw/hidraw*/device/uevent` → `HID_ID=...:000015A2:00000003`;
- `/sys/class/input/event*/device/{name,id/vendor,id/product}`.

Como `/dev/hidraw*` é `0600 root:root`, a GUI inicia apenas `capture_helper.py` por
`pkexec`. O helper abre os dois dispositivos, indica `waiting_start`, espera a GUI criar o
arquivo `start`, envia o relatório de ativação do acelerômetro (`--init-output
0000780003000000`) e então grava a captura. A GUI escreve `stop` se você cancelar.

## Formato do JSONL

Primeira linha:

```json
{"kind":"capture","app":"zeebo-boomerang-guided","version":1,"hidraw":"/dev/hidraw1","evdev":"/dev/input/event12","duration_seconds":37.0,"report_size":10,"init_output":"0000780003000000","started_wall":...}
```

Linhas de dados (exemplos):

```json
{"t":0.0,"src":"tx","hex":"0000780003000000","written":8,"error":null}
{"t":1.234,"src":"hidraw","len":10,"hex":"7d85bfff0b07be5a0000"}
{"t":1.234,"src":"evdev","type":3,"code":0,"value":125}
{"t":1.234,"src":"evdev","type":1,"code":288,"value":1}
```

Última linha:

```json
{"kind":"summary","started_wall":...,"ended_wall":...,"duration_seconds":37.0,"requested_duration_seconds":37.0,"stopped_early":false,"hidraw_reports":4625,"evdev_events":123,"report_size":10}
```

## Diagnóstico

- **“Dispositivo não encontrado”**: confira `lsusb | grep 15a2:0003` e `/dev/hidraw*`;
  clique em **Atualizar dispositivo**.
- **Autenticação cancelada**: o pkexec retorna 126; clique novamente em iniciar.
- **Captura sem eventos**: o controle pode ter dormido; o pré-roteiro pede para acordá-lo
  com 1, 2 e HOME. O arquivo ainda contém o heartbeat do receiver (se o `/dev/hidraw`
  estiver acessível).
- **Visualização dos dados**: o `capture.jsonl` pode ser analisado por scripts Python; o
  campo `src` separa `hidraw` de `evdev`.

## Validação já executada

- `python3 -m py_compile` nos dois arquivos: OK.
- Detecção sysfs: encontrou `/dev/hidraw1` e `/dev/input/event12`.
- Helper testado com FIFOs simulando os dois dispositivos: 124 relatórios HID e 124 eventos
  evdev em 1,2 s, com cabeçalho e resumo corretos.
- GUI aberta em `DISPLAY=:0` e revisada visualmente; layout e fundos corrigidos.
- Monitor ao vivo testado com um relatório HID simulado: decode de X/Y/Z, botões e hat OK.
- Ativação do acelerômetro validada no hardware real com
  `--init-output 0000780003000000`.
