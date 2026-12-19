# Capturas

Evidências brutas coletadas em 2026-12-19 com o receiver `15a2:0003` nativo de `/dev/hidraw*` e
`/dev/input/event*`. Cada `capture.jsonl` tem cabeçalho, linhas `hidraw`/`evdev`/`tx` e resumo.

| Caminho | O que é |
|---|---|
| `axis-live/` | Captura contínua com o receiver ativado (70 s; 8.773 relatórios HID, 35.989 eventos evdev) para acompanhar os eixos em movimento. |
| `axis-sign/` | Captura marcada com o botão 1 (77 s; 9.640 HID, 40.309 evdev). É a fonte dos sinais dos eixos e da escala medida de ~45,3 contagens/g. Marcadores em 10,12 s, 18,32 s, 25,61 s e 32,20 s. |
| `calibration-live/` | Sessão curta de estabilidade/calibração (39 s; 4.872 HID, 10 evdev). |
| `session-20261219-141332/` | Primeira sessão da captura guiada (37 s; 4.688 HID, 50 evdev). |
| `monitor-20261219-145738/` | Sessão do monitor ao vivo (522 s; 65.284 HID, 274.383 evdev; inclui exploração de micro-movimentos). |
| `monitor-20261219-145856/` | Sessão do monitor ao vivo (208 s; 25.997 HID, 110.698 evdev). |
| `monitor-20261219-150634/` | Sessão do monitor ao vivo com marcadores de calibração (`calibration-markers.jsonl`). |
| `monitor-20261219-151134/` | Sessão do monitor ao vivo (47 s; 5.934 HID, 26.948 evdev). |
| `output-probe-20261219-142335.jsonl` | Sonda inicial de relatórios de saída (sem ativação do acelerômetro). |
| `output-probe-20261219-142631.jsonl` | Segunda sonda de saída. |
| `output-probe-20261219-144339.jsonl` | Sonda que ativou o acelerômetro com `0000780003000000` (5.125 HID, 14.051 evdev). |
| `usbmon-probe.json` | Comparação entre escrita `hidraw` e `SET_REPORT` direto via usbmon. |
| `status.json` | Status da sonda de saída de 20261219-144339 com os quatro pacotes testados. |

Observações:

- Arquivos `STOP` e diretórios `control/start`/`control/stop` são temporários do helper `pkexec` e
  não fazem parte das capturas publicadas.
- Alguns cabeçalhos/status preservam caminhos absolutos da máquina de captura; os scripts atuais
  derivam os caminhos da raiz do repositório.
- `capture.jsonl` pode ser lido com qualquer parser JSONL; o campo `src` separa `hidraw`, `evdev` e
  `tx` (escrita de ativação).
