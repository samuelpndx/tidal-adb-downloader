# Tidal Android Album Downloader

Script em Python para baixar para uso offline todos os álbuns salvos na sua biblioteca do Tidal no Android, via depuração USB (`adb`).

Não precisa de root nem de bibliotecas externas: ele usa só a biblioteca padrão do Python e a árvore de acessibilidade do Android (`uiautomator`) para navegar pelo app.

## Como funciona

Por padrão, o script fica observando a porta USB pelo `adb devices`. Assim que aparece um aparelho autorizado, ele acorda a tela, abre o Tidal (`com.aspiro.tidal`) e vai até **Coleção > Álbuns** (funciona com o app em português ou inglês).

A partir daí, percorre os álbuns visíveis na tela, abre um por um e checa se o download já foi feito. Se ainda não estiver salvo offline, toca no botão de download e grava o título no `tidal_state.json`. Se você interromper no meio ou rodar de novo depois, ele pula o que já foi processado e segue rolando a lista devagar até o fim.

## Pré-requisitos

No Linux, tenha o Python 3 e o `adb` instalados:

```bash
# Fedora
sudo dnf install android-tools

# Ubuntu / Debian
sudo apt install adb
```

No Android:

1. Ative as **Opções do desenvolvedor** em **Configurações > Sobre o telefone** tocando 7 vezes em **Número da versão**.
2. Em **Sistema > Opções do desenvolvedor**, ligue a **Depuração USB**.
3. Plugue o cabo USB e aceite o aviso **Permitir depuração USB** (marque para sempre permitir neste computador se quiser usar o modo automático).
4. Deixe o Tidal instalado, logado na sua conta e com a tela desbloqueada durante o processo.

## Uso

Clone o repositório e entre na pasta do projeto. Não há nada para instalar via `pip`.

Antes de sair baixando tudo, vale fazer um teste em modo simulação (`--dry-run`) limitado aos primeiros álbuns:

```bash
python3 tidal_downloader.py --once --dry-run --max-albums 5
```

Para deixar rodando em espera até você plugar o celular na USB:

```bash
python3 tidal_downloader.py
```

Para rodar uma única vez no aparelho já conectado e encerrar ao terminar:

```bash
python3 tidal_downloader.py --once
```

### Opções de linha de comando

| Flag | Padrão | Descrição |
| --- | --- | --- |
| `--once` | desativado | Executa uma única vez no dispositivo conectado e encerra. |
| `--dry-run` | desativado | Navega pelos álbuns sem tocar no botão de download. |
| `--max-albums N` | sem limite | Limita a quantidade de álbuns processados na execução. |
| `--delay S` | `1.5` | Pausa em segundos após iniciar o download de cada álbum. |
| `--poll-interval S` | `2.0` | Intervalo em segundos para checar novos dispositivos USB. |
| `--state-file ARQ` | `tidal_state.json` | Arquivo JSON onde os álbuns já processados são salvos. |
| `--ignore-state` | desativado | Ignora o arquivo de estado e verifica todos os álbuns novamente. |
| `--serial ID` | automático | Seleciona um dispositivo específico quando há mais de um conectado. |
| `--dump-ui` | desativado | Imprime os elementos da tela atual do Android e sai. |

## Estrutura

O projeto se resume a dois arquivos: `tidal_downloader.py` (navegação no Tidal, leitura da lista de álbuns, controle de estado e CLI) e `adb_helper.py` (wrapper leve sobre o `adb` e parser do XML do `uiautomator`).

## Limitações e ajustes

Como a automação lê os textos e a estrutura da tela do Tidal, uma atualização do app pode mudar algum botão e quebrar a navegação. Se acontecer, rode com `--dump-ui` na tela que falhou para ver os nós do `uiautomator` e ajustar os rótulos no topo de `tidal_downloader.py`.

Por enquanto, o script baixa apenas os álbuns salvos na coleção; playlists e faixas avulsas ficam de fora.

## Licença

Distribuído sob a licença [MIT](LICENSE).
