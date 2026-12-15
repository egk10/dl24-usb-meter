# [USB BLE Power Meter](https://lanrat.github.io/usb-meter/)

[lanrat.github.io/usb-meter](https://lanrat.github.io/usb-meter/)

## Information

This webapp makes use of [WebBluetooth](https://web.dev/bluetooth/) to read data
from the cheap Atorch power meters. Any web browser with WebBluetooth support
should work, including Chrome based browsers on desktop and Android.

## Screenshots

<img width="846" alt="screenshot" src="https://user-images.githubusercontent.com/164192/192336525-22cdd0de-6e44-452f-af97-06c34b4559b4.png">

### Hardware

![image](https://user-images.githubusercontent.com/164192/192333803-254ac224-3aea-4b4d-8908-5ecca27195f1.png)

This should work with most of the power meters made by Atorch. It has only been
tested with the USB version, but the others should work too. (pull requests welcome).

This should work with any hardware that is supported by the
[E-test](https://play.google.com/store/apps/details?id=com.tang.etest.e_test) app.

The specific model used for development was the `Atorch J7-C`, purchased [here](https://www.aliexpress.com/item/3256802185219181.html).

### DC meter / electronic loads

It was additionaly tested for **DL24** electronic load which works in DC meter mode when using ATorch protocol (the one used by E-test app). It is limited compared to USB meter mode. There are possibilities to get more data out of the meter using PX100 protocol.

Main issues with DC meter mode:

- capacity meter has resolution of 10 mAh, which means that least significant digit of measurement is always 0
- energy meter is not available
- `USB Data -/+` field is listed but unavailable

## Building

To build yourself:

```shell
npm install
npm run build
```

## Gravar no servidor

O `server.py` serve a pasta `public/` e grava os CSV que a página envia. Só usa a
biblioteca padrão do Python 3. Não há autenticação: o padrão escuta em
`127.0.0.1`, no mesmo endereço e porta do `python3 -m http.server` de hoje, para
continuar atrás da tailnet.

Gere o JavaScript e suba o servidor, a partir da raiz do repositório:

```shell
npm install
npm run build
python3 server.py
```

A página abre em <http://127.0.0.1:8765/>. **Save** continua baixando `data.csv`
no aparelho. **Salvar no servidor** manda esse mesmo CSV para `POST /api/upload`.
**Auto-save** começa desligado e o navegador lembra a escolha. Ligado, envia de
novo a cada 60 segundos enquanto houver leitura.

A aba gera um id e manda em `X-Session`. O servidor guarda um arquivo por sessão
e cada envio substitui o conteúdo. Sem esse cabeçalho, cada POST cria um arquivo
novo. O nome é sempre `dl24-YYYYMMDD-HHMMSS.csv`, na hora local do servidor. O
cliente não escolhe o nome.

Variáveis de ambiente:

- `DL24_HOST` — endereço de escuta. Padrão: `127.0.0.1`
- `DL24_PORT` — porta. Padrão: `8765`
- `DL24_DATA_DIR` — pasta dos CSV, criada se não existir. Padrão: `~/dl24-data`

A lista é `GET /api/files` (nome, tamanho, mtime). O download é
`GET /api/files/<nome>`.

Unidade systemd de usuário em `~/.config/systemd/user/dl24-usb-meter.service`
(ajuste o diretório se o clone não estiver em `~/dl24-usb-meter`):

```ini
[Unit]
Description=DL24 USB meter (página e CSV)

[Service]
WorkingDirectory=%h/dl24-usb-meter
Environment=DL24_HOST=127.0.0.1
Environment=DL24_PORT=8765
Environment=DL24_DATA_DIR=%h/dl24-data
ExecStart=/usr/bin/python3 %h/dl24-usb-meter/server.py
Restart=on-failure

[Install]
WantedBy=default.target
```

```shell
systemctl --user daemon-reload
systemctl --user enable --now dl24-usb-meter.service
```

Para a unidade seguir no ar sem uma sessão gráfica, `loginctl enable-linger "$USER"`.
Se a página abrir sem esse servidor (por exemplo no GitHub Pages), o botão avisa
e o resto da página continua valendo.

## References

* <https://github.com/NiceLabs/atorch-console/blob/master/docs/protocol-design.md>
* <https://github.com/syssi/esphome-atorch-dl24>
