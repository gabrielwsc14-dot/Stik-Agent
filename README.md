# Stik Agent

[![Build](https://github.com/gabrielwsc14-dot/Stik-Agent/actions/workflows/build.yml/badge.svg)](https://github.com/gabrielwsc14-dot/Stik-Agent/actions)
[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](https://opensource.org/licenses/MIT)
[![Release](https://img.shields.io/github/v/release/gabrielwsc14-dot/Stik-Agent)](https://github.com/gabrielwsc14-dot/Stik-Agent/releases)

Agente de IA de código aberto que roda no seu Linux. **Vê a sua tela**, executa consultas seguras diretamente e pede aprovação para mudanças e ações críticas. Aceita **qualquer provedor de IA** — NVIDIA, Google, OpenAI, Anthropic, Groq, DeepSeek, OpenRouter ou Ollama local. Você usa a sua própria chave.

## ⬇️ Baixar

| Plataforma | Arquivo | Link |
|---|---|---|
| 🐧 **Linux** (Debian/Ubuntu/Mint) | `stik-agent_*_amd64.deb` | [**Baixar .deb**](https://github.com/gabrielwsc14-dot/Stik-Agent/releases/latest) |
| 🪟 **Windows** | `StikAgent.exe` | [**Baixar .exe**](https://github.com/gabrielwsc14-dot/Stik-Agent/releases/latest) |
| 📦 **Código-fonte** | `.zip` / `.tar.gz` | [**Ver releases**](https://github.com/gabrielwsc14-dot/Stik-Agent/releases/latest) |

> Todas as versões ficam em [**Releases**](https://github.com/gabrielwsc14-dot/Stik-Agent/releases).

### Instalar no Linux

Baixe o `.deb` da [última release](https://github.com/gabrielwsc14-dot/Stik-Agent/releases/latest) e rode:

```bash
sudo dpkg -i stik-agent_*.deb
sudo apt install -f
```

## Ferramentas locais

No modo agente, o Stik pode buscar arquivos por nome ou conteúdo, ler trechos,
listar pastas e consultar bateria, disco, processos e rede. Também pode abrir
aplicativos/arquivos e, após confirmação, editar arquivos, executar comandos
que não sejam consultas seguras, usar `sudo`, bloquear a tela ou suspender o
computador. A interface limita a exibição de saídas longas.

As buscas começam na pasta pessoal por padrão; informe `diretorio` para limitar
o escopo. ## Provedores e perfis

O roteador lê as chaves de `~/.config/assistente/config.json` ou das variáveis
de ambiente usuais (`NVIDIA_API_KEY`, `GEMINI_API_KEY`, `OPENAI_API_KEY`,
`ANTHROPIC_API_KEY`, `GROQ_API_KEY`, `DEEPSEEK_API_KEY` e `OPENROUTER_API_KEY`).
O formato legado com `chave` e `modelo` continua aceito. No chat DEV, use
`/provedor`, `/modelo` e `/perfil auto|rapido|pesado`; as configurações também
estão disponíveis em Personalidade e memória.

O perfil automático escolhe uma rota rápida para perguntas diretas e uma rota
mais capaz para código, análises longas ou imagens. Com fallback ativado, o
provedor principal é tentado primeiro e os seguintes usam a prioridade definida.
O fallback só troca de provedor antes de emitir texto, para não duplicar respostas.
Identificadores de modelos e sua disponibilidade dependem de cada provedor;
podem ser ajustados na configuração. Ollama usa o endpoint local padrão e requer
que o servidor e o modelo estejam disponíveis.

Para validar o roteador e as ferramentas localmente:

```bash
python3 -m unittest -v test_api_router test_stik_tools
python3 -m py_compile assistente.py assistente_dev.py api_router.py ui_theme.py stik_tools.py
```
