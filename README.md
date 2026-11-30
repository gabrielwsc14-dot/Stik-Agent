## ⬇️ Baixar

| Plataforma | Arquivo | Link |
|---|---|---|
| 🐧 **Linux** (Debian/Ubuntu/Mint) | `stik-agent_*_amd64.deb` | [**Baixar da última release**](https://github.com/gabrielwsc14-dot/Stik-Agent/releases/latest) |
| 🪟 **Windows** | `StikAgent.exe` | [**Baixar da última release**](https://github.com/gabrielwsc14-dot/Stik-Agent/releases/latest) |
| 📦 **Build mais recente da `main`** | `windows-build` / `linux-build` | [**Ver builds e artefatos no Actions**](https://github.com/gabrielwsc14-dot/Stik-Agent/actions/workflows/build.yml) |

> Cada push à `main` gera artefatos para Windows e Linux. Na página do Actions, abra a execução mais recente concluída e baixe o artefato na seção **Artifacts**. Os artefatos ficam disponíveis por 90 dias.
>
> Os arquivos em **Releases** são publicados quando uma tag de versão `v*` é enviada.

### Instalar no Linux

Baixe o `.deb` da [última release](https://github.com/gabrielwsc14-dot/Stik-Agent/releases/latest) e rode:

```bash
sudo dpkg -i stik-agent_*.deb
sudo apt install -f
```
