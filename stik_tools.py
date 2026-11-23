"""Ferramentas locais do Stik Agent, separadas da interface Tk."""

import fnmatch
import os
import re
import shlex
import shutil
import socket
import subprocess
import tempfile

MAX_SAIDA = 8000
MAX_BUSCA = 40
MAX_DIRETORIOS = 10000
MAX_ARQUIVOS_BUSCA = 20000
MAX_ARQUIVO_BUSCA = 1_000_000
MAX_BYTES_BUSCA = 50_000_000
PASTAS_IGNORADAS = {
    ".git", ".cache", ".local", ".venv", "venv", "node_modules",
    "__pycache__", "proc", "sys", "dev",
}

COMANDOS_LEITURA = {
    "ls", "cat", "head", "tail", "wc", "file", "stat", "find", "grep", "rg",
    "tree", "pwd", "echo", "printf", "which", "whereis", "type",
    "ps", "pstree", "pidof", "pgrep", "df", "du",
    "free", "uptime", "uname", "hostname", "whoami", "id", "groups", "lsblk",
    "lscpu", "lsusb", "lspci", "lsof", "date", "cal", "ss", "netstat", "ip",
    "ifconfig", "ping", "traceroute", "dig", "nslookup", "host", "journalctl",
    "dmesg", "xdg-open", "gtk-launch", "gio", "notify-send", "whatis",
    "apropos", "neofetch", "fastfetch",
}
SUBCOMANDOS_LEITURA = {
    "git": {"status", "log", "diff", "show", "branch", "remote", "tag",
            "describe", "rev-parse", "ls-files", "blame", "shortlog"},
    "systemctl": {"status", "list-units", "list-unit-files", "show", "is-active",
                  "is-enabled", "cat"},
    "pip": {"list", "show", "freeze", "check"},
    "pip3": {"list", "show", "freeze", "check"},
    "npm": {"list", "ls", "view", "show", "outdated"},
    "yarn": {"list", "info", "why"},
    "snap": {"list", "info"},
    "apt": {"list", "search", "show", "policy"},
    "docker": {"ps", "images", "logs", "inspect", "version", "info"},
    "podman": {"ps", "images", "logs", "inspect", "version", "info"},
}
PADROES_PERIGOSOS = (
    r"\brm\s+-[^\s]*r[^\s]*f[^\s]*\s+/",
    r"\bmkfs(?:\.\w+)?\b",
    r"\bdd\s+if=.*\bof=/dev/",
    r">\s*/dev/sd",
    r":\(\)\s*\{.*\};\s*:",
    r"\bchmod\s+-R\s+777\s+/",
    r"\bchown\s+-R\s+\S+\s+/",
    r"\bwipefs\b",
    r"\bshred\s+/dev/",
)
_RE_PERIGOSO = re.compile("|".join(PADROES_PERIGOSOS), re.I)
ACOES_VALIDAS = {
    "executar", "ler", "listar", "editar", "abrir", "ver_tela",
    "buscar_nome", "buscar_conteudo", "informacao_sistema", "bloquear", "suspender",
}


def comando_e_seguro(comando):
    """Permite execução sem confirmação apenas para um comando de consulta simples."""
    if not isinstance(comando, str) or not comando.strip() or len(comando) > 2048:
        return False
    if re.search(r"[\n\r;&|<>`$()]|\\", comando):
        return False
    try:
        args = shlex.split(comando, posix=True)
    except ValueError:
        return False
    if not args:
        return False

    comando_base = os.path.basename(args[0])
    if comando_base == "sudo" or comando_base not in COMANDOS_LEITURA:
        if comando_base not in SUBCOMANDOS_LEITURA:
            return False
    if _RE_PERIGOSO.search(comando):
        return False

    if comando_base in SUBCOMANDOS_LEITURA:
        if len(args) < 2 or args[1] not in SUBCOMANDOS_LEITURA[comando_base]:
            return False
    if comando_base == "find" and any(
        arg in {"-delete", "-exec", "-execdir", "-ok", "-okdir", "-fprint", "-fls"}
        for arg in args[1:]
    ):
        return False
    if comando_base == "rg" and any(
        arg == "--pre" or arg.startswith("--pre=") for arg in args[1:]
    ):
        return False
    if comando_base in {"grep", "rg"} and any(
        arg in {"--no-ignore-parent"} for arg in args[1:]
    ):
        return False
    return True


def comando_usa_sudo(comando):
    if not isinstance(comando, str):
        return False
    try:
        esperando_comando = True
        for token in shlex.split(comando):
            if token in {";", "|", "||", "&&"}:
                esperando_comando = True
            elif esperando_comando:
                if os.path.basename(token) == "sudo":
                    return True
                esperando_comando = False
        return False
    except ValueError:
        return bool(re.search(r"\bsudo\b", comando))


def acao_requer_aprovacao(dados):
    if not isinstance(dados, dict):
        return True
    acao = dados.get("acao")
    if not isinstance(acao, str):
        return True
    if acao in {"editar", "bloquear", "suspender"}:
        return True
    if acao == "executar":
        comando = dados.get("comando", "")
        return bool(dados.get("sudo")) or comando_usa_sudo(comando) or not comando_e_seguro(comando)
    return False


def comando_perigoso(comando):
    return isinstance(comando, str) and bool(_RE_PERIGOSO.search(comando))


def validar_acao(dados):
    if not isinstance(dados, dict):
        return False, "JSON não é objeto"
    acao = dados.get("acao")
    if not isinstance(acao, str) or acao not in ACOES_VALIDAS:
        return False, f"ação inválida: {acao!r}"
    if acao == "executar":
        if not isinstance(dados.get("comando"), str) or not dados["comando"].strip():
            return False, "'comando' vazio"
    elif acao in {"ler", "listar"}:
        if not isinstance(dados.get("caminho"), str) or not dados["caminho"].strip():
            return False, "'caminho' vazio"
        if acao == "ler":
            inicio = dados.get("inicio", 1)
            linhas = dados.get("linhas", 120)
            if not isinstance(inicio, int) or isinstance(inicio, bool) or inicio < 1:
                return False, "'inicio' deve ser um inteiro positivo"
            if (not isinstance(linhas, int) or isinstance(linhas, bool)
                    or not 1 <= linhas <= 300):
                return False, "'linhas' deve estar entre 1 e 300"
    elif acao == "editar":
        if not isinstance(dados.get("caminho"), str) or not dados["caminho"].strip():
            return False, "'caminho' vazio"
        if not isinstance(dados.get("conteudo"), str):
            return False, "campo 'conteudo' faltando"
        modo = dados.get("modo", "substituir")
        if not isinstance(modo, str) or modo not in {"criar", "substituir", "append"}:
            return False, f"modo inválido: {dados.get('modo')!r}"
    elif acao == "abrir":
        if not (isinstance(dados.get("alvo"), str) and dados["alvo"].strip()) and not (
            isinstance(dados.get("caminho"), str) and dados["caminho"].strip()
        ):
            return False, "informe 'alvo' ou 'caminho'"
    elif acao == "buscar_nome":
        if not isinstance(dados.get("termo"), str) or not dados["termo"].strip():
            return False, "'termo' vazio"
        if not isinstance(dados.get("diretorio", "~"), str):
            return False, "'diretorio' deve ser texto"
    elif acao == "buscar_conteudo":
        if not isinstance(dados.get("termo"), str) or not dados["termo"].strip():
            return False, "'termo' vazio"
        if not isinstance(dados.get("diretorio", "~"), str):
            return False, "'diretorio' deve ser texto"
    elif acao == "informacao_sistema":
        categoria = dados.get("categoria", "resumo")
        if not isinstance(categoria, str) or categoria not in {
            "resumo", "bateria", "disco", "processos", "rede",
        }:
            return False, f"categoria inválida: {categoria!r}"
    return True, None


def resumo_acao(dados):
    acao = dados.get("acao")
    if acao == "executar":
        return f"executar: {dados.get('comando', '')}"
    if acao in {"ler", "listar"}:
        complemento = ""
        if acao == "ler":
            complemento = f" (linhas {dados.get('inicio', 1)}–"
            complemento += f"{dados.get('inicio', 1) + dados.get('linhas', 120) - 1})"
        return f"{'ler' if acao == 'ler' else 'listar'}: {dados.get('caminho', '')}{complemento}"
    if acao == "editar":
        return f"editar: {dados.get('caminho', '')} ({dados.get('modo', 'substituir')})"
    if acao == "abrir":
        return f"abrir: {dados.get('alvo') or dados.get('caminho')}"
    if acao == "ver_tela":
        return "ver tela"
    if acao == "buscar_nome":
        return f"buscar nomes contendo {dados.get('termo')!r}"
    if acao == "buscar_conteudo":
        return f"buscar conteúdo {dados.get('termo')!r}"
    if acao == "informacao_sistema":
        return f"consultar {dados.get('categoria', 'resumo')} do sistema"
    if acao in {"bloquear", "suspender"}:
        return acao
    return str(dados)


def _resultado(saida="", erro="", ok=True, **extras):
    def limitar(texto):
        if len(texto) <= MAX_SAIDA:
            return texto
        marcador = "\n[saída truncada]"
        return texto[:MAX_SAIDA - len(marcador)] + marcador

    return {"ok": ok, "saida": limitar(saida), "erro": limitar(erro), **extras}


def _caminho(dados):
    caminho = os.path.expanduser(dados.get("caminho") or dados.get("diretorio") or "~")
    return os.path.abspath(caminho)


def _ler(dados):
    caminho = _caminho(dados)
    inicio = dados.get("inicio", 1)
    quantidade = dados.get("linhas", 120)
    linhas = []
    tamanho = 0
    truncado = False
    with open(caminho, encoding="utf-8", errors="replace") as arquivo:
        for numero, linha in enumerate(arquivo, start=1):
            if numero < inicio:
                continue
            if len(linhas) >= quantidade:
                break
            if tamanho + len(linha) > 12000:
                truncado = True
                break
            linhas.append(linha)
            tamanho += len(linha)
    saida = "".join(linhas)
    if not linhas:
        return _resultado(f"(nenhuma linha a partir da linha {inicio})")
    if truncado:
        saida += "\n[trecho limitado]"
    return _resultado(saida)


def _listar(dados):
    caminho = _caminho(dados)
    entradas = []
    with os.scandir(caminho) as itens:
        for item in itens:
            if len(entradas) == MAX_BUSCA:
                break
            try:
                st = item.stat(follow_symlinks=False)
                tipo = "d" if item.is_dir(follow_symlinks=False) else (
                    "l" if item.is_symlink() else "-"
                )
                entradas.append(f"{tipo} {st.st_size:>10}  {item.name}")
            except OSError as erro:
                entradas.append(f"? {'':>10}  {item.name} ({erro.strerror})")
    saida = "\n".join(sorted(entradas, key=str.casefold)) or "(vazio)"
    if len(entradas) == MAX_BUSCA:
        saida += f"\n[exibição limitada a {MAX_BUSCA} itens]"
    return _resultado(saida)


def _percorrer(dados, erros=None, limites=None):
    raiz = _caminho(dados)
    if not os.path.isdir(raiz):
        raise NotADirectoryError(raiz)
    quantidade = 0
    callback = (lambda erro: erros.append(erro)) if erros is not None else None
    for diretorio, nomes, arquivos in os.walk(raiz, topdown=True, onerror=callback):
        nomes[:] = sorted(
            (nome for nome in nomes if nome not in PASTAS_IGNORADAS),
            key=str.casefold,
        )
        quantidade += 1
        if quantidade > MAX_DIRETORIOS:
            if limites is not None:
                limites.append("pastas")
            break
        yield diretorio, nomes, arquivos


def _buscar_nome(dados):
    termo = dados["termo"].casefold()
    resultados = []
    limitado = False
    erros = []
    limites = []
    verificados = 0
    for diretorio, _nomes, arquivos in _percorrer(dados, erros, limites):
        for nome in arquivos:
            verificados += 1
            if termo in nome.casefold() or fnmatch.fnmatch(nome.casefold(), termo):
                resultados.append(os.path.join(diretorio, nome))
                if len(resultados) >= MAX_BUSCA:
                    limitado = True
                    break
            if verificados >= MAX_ARQUIVOS_BUSCA:
                limitado = True
                break
        if limitado:
            break
    texto = "\n".join(resultados) or "Nenhum arquivo encontrado."
    if limitado:
        texto += f"\n[busca limitada; exibindo até {MAX_BUSCA} resultados]"
    if erros:
        texto += f"\n[{len(erros)} pastas não puderam ser lidas]"
    if limites:
        texto += f"\n[varredura limitada a {MAX_DIRETORIOS} pastas]"
    return _resultado(texto)


def _buscar_conteudo(dados):
    termo = dados["termo"].casefold()
    resultados = []
    total_lidos = 0
    total_bytes = 0
    erros = []
    limitado = False
    ignorados_grandes = 0
    ignorados_binarios = 0
    limites = []
    for diretorio, _nomes, arquivos in _percorrer(dados, erros, limites):
        for nome in arquivos:
            caminho = os.path.join(diretorio, nome)
            try:
                total_lidos += 1
                if total_lidos > MAX_ARQUIVOS_BUSCA:
                    limitado = True
                    break
                if os.path.islink(caminho):
                    continue
                tamanho = os.path.getsize(caminho)
                if tamanho > MAX_ARQUIVO_BUSCA:
                    ignorados_grandes += 1
                    continue
                if total_bytes + tamanho > MAX_BYTES_BUSCA:
                    limitado = True
                    break
                total_bytes += tamanho
                with open(caminho, "rb") as arquivo:
                    conteudo = arquivo.read(MAX_ARQUIVO_BUSCA)
                if b"\0" in conteudo:
                    ignorados_binarios += 1
                    continue
                for numero, linha in enumerate(
                    conteudo.decode("utf-8", errors="replace").splitlines(), start=1
                ):
                    if termo in linha.casefold():
                        trecho = linha.strip()
                        if len(trecho) > 240:
                            trecho = trecho[:237] + "..."
                        resultados.append(f"{caminho}:{numero}: {trecho}")
                        if len(resultados) >= MAX_BUSCA:
                            break
            except OSError:
                erros.append(caminho)
                continue
            if len(resultados) >= MAX_BUSCA:
                break
        if len(resultados) >= MAX_BUSCA or limitado:
            break
    texto = "\n".join(resultados) or "Nenhuma ocorrência encontrada."
    if len(resultados) >= MAX_BUSCA:
        texto += f"\n[resultado limitado a {MAX_BUSCA} ocorrências]"
    if limitado:
        texto += "\n[busca limitada por segurança]"
    if erros:
        texto += f"\n[{len(erros)} arquivos não puderam ser lidos]"
    if ignorados_grandes:
        texto += f"\n[{ignorados_grandes} arquivos acima de 1 MB foram ignorados]"
    if ignorados_binarios:
        texto += f"\n[{ignorados_binarios} arquivos binários foram ignorados]"
    if limites:
        texto += f"\n[varredura limitada a {MAX_DIRETORIOS} pastas]"
    texto += f"\n[verificados: {total_lidos} arquivos]"
    return _resultado(texto, arquivos_verificados=total_lidos)


def _informacao_bateria():
    resultados = []
    raiz = "/sys/class/power_supply"
    try:
        nomes = sorted(os.listdir(raiz))
    except OSError:
        nomes = []
    for nome in nomes:
        pasta = os.path.join(raiz, nome)
        try:
            with open(os.path.join(pasta, "type"), encoding="ascii") as arquivo:
                tipo = arquivo.read().strip()
            if tipo not in {"Battery", "UPS"}:
                continue
            dados = [nome]
            for campo, rotulo in (("capacity", "carga"), ("status", "estado")):
                try:
                    with open(os.path.join(pasta, campo), encoding="ascii") as arquivo:
                        dados.append(f"{rotulo}: {arquivo.read().strip()}")
                except OSError:
                    pass
            resultados.append(" · ".join(dados))
        except OSError:
            continue
    return "\n".join(resultados) or "Bateria não detectada (pode ser um desktop)."


def _informacao_disco():
    uso = shutil.disk_usage(os.path.expanduser("~"))
    gib = 1024 ** 3
    return (f"Partição da pasta pessoal: {uso.used / gib:.1f} GiB usados / "
            f"{uso.total / gib:.1f} GiB ({uso.free / gib:.1f} GiB livres)")


def _informacao_processos():
    proc = subprocess.run(
        ["ps", "-eo", "pid,comm,%cpu,%mem", "--sort=-%cpu"],
        text=True, capture_output=True, timeout=5, check=False,
    )
    if proc.returncode:
        return proc.stderr.strip() or "Não foi possível consultar os processos."
    return "\n".join(proc.stdout.splitlines()[:11])


def _informacao_rede():
    linhas = []
    try:
        nomes = [nome for _indice, nome in socket.if_nameindex()]
    except OSError as erro:
        return f"Não foi possível consultar interfaces: {erro}"
    for nome in nomes:
        estado = "desconhecido"
        caminho = os.path.join("/sys/class/net", nome, "operstate")
        try:
            with open(caminho, encoding="ascii") as arquivo:
                estado = arquivo.read().strip()
        except OSError:
            pass
        linhas.append(f"{nome}: {estado}")
    executavel = shutil.which("ip")
    if executavel:
        proc = subprocess.run(
            [executavel, "-brief", "address"], text=True,
            capture_output=True, timeout=5, check=False,
        )
        if proc.returncode == 0 and proc.stdout.strip():
            linhas.append(proc.stdout.strip())
    return "\n".join(linhas) or "Nenhuma interface de rede detectada."


def _informacao_sistema(dados):
    categoria = dados.get("categoria", "resumo")
    funcoes = {
        "bateria": _informacao_bateria,
        "disco": _informacao_disco,
        "processos": _informacao_processos,
        "rede": _informacao_rede,
    }
    if categoria == "resumo":
        saida = [
            f"Bateria: {_informacao_bateria()}",
            f"Disco: {_informacao_disco()}",
            "Processos (mais ativos):\n" + "\n".join(
                _informacao_processos().splitlines()[:6]
            ),
            "Rede: " + _informacao_rede(),
        ]
    else:
        saida = [funcoes[categoria]()]
    return _resultado("\n".join(saida))


def _executar_comando(comando, usar_sudo, senha_sudo):
    tokens = shlex.split(comando, posix=True)
    if usar_sudo or comando_usa_sudo(comando):
        if not senha_sudo:
            return _resultado(erro="sudo exige aprovação e senha.", ok=False)
        proc = subprocess.run(
            ["sudo", "-S", "-p", "", "bash", "-lc", comando],
            input=senha_sudo + "\n", text=True, capture_output=True,
            timeout=180, check=False,
        )
    elif comando_e_seguro(comando):
        tokens = [os.path.expanduser(token) for token in tokens]
        executavel = shutil.which(tokens[0])
        if not executavel:
            return _resultado(erro=f"comando não encontrado: {tokens[0]}", ok=False)
        tokens[0] = executavel
        proc = subprocess.run(
            tokens, text=True, capture_output=True, timeout=30, check=False,
        )
    else:
        proc = subprocess.run(
            ["bash", "-lc", comando], text=True, capture_output=True,
            timeout=180, check=False,
        )
    return _resultado(
        saida=proc.stdout or "", erro=proc.stderr or "",
        ok=proc.returncode == 0, codigo=proc.returncode,
    )


def _editar(dados):
    caminho = _caminho(dados)
    modo = dados.get("modo", "substituir")
    conteudo = dados["conteudo"]
    existe = os.path.exists(caminho)
    if modo == "criar" and existe:
        return _resultado(erro=f"já existe: {caminho}", ok=False)
    antigo = ""
    permissao = 0o644
    if existe:
        st = os.stat(caminho)
        permissao = st.st_mode & 0o777
        with open(caminho, encoding="utf-8", errors="replace") as arquivo:
            antigo = arquivo.read()
    novo = antigo + conteudo if modo == "append" else conteudo
    pasta = os.path.dirname(caminho) or "."
    os.makedirs(pasta, exist_ok=True)
    descritor, temporario = tempfile.mkstemp(prefix=".stik-agent-", dir=pasta)
    try:
        with os.fdopen(descritor, "w", encoding="utf-8") as arquivo:
            arquivo.write(novo)
        os.chmod(temporario, permissao)
        os.replace(temporario, caminho)
    finally:
        try:
            os.remove(temporario)
        except FileNotFoundError:
            pass
    return _resultado(f"Arquivo gravado ({len(novo)} caracteres).")


def _abrir(dados):
    if dados.get("alvo"):
        alvo = dados["alvo"].strip()
        if not re.fullmatch(r"[\w.+-]+(?:\.desktop)?", alvo, flags=re.UNICODE):
            return _resultado(erro="nome de aplicativo inválido.", ok=False)
        executavel = shutil.which("gtk-launch")
        if not executavel:
            return _resultado(erro="gtk-launch não encontrado.", ok=False)
        identificador = alvo.removesuffix(".desktop")
        subprocess.Popen(
            [executavel, identificador],
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            start_new_session=True,
        )
        return _resultado(f"Abrindo {alvo}.")
    caminho = _caminho(dados)
    executavel = shutil.which("xdg-open")
    if not executavel:
        return _resultado(erro="xdg-open não encontrado.", ok=False)
    subprocess.Popen(
        [executavel, caminho], stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL, start_new_session=True,
    )
    return _resultado("Abrindo arquivo.")


def _executar_acao_sistema(acao):
    if acao == "bloquear":
        loginctl = shutil.which("loginctl")
        if loginctl:
            proc = subprocess.run(
                [loginctl, "lock-session"], text=True, capture_output=True,
                timeout=10, check=False,
            )
            if proc.returncode == 0:
                return _resultado("Tela bloqueada.")
        protetor = shutil.which("xdg-screensaver")
        if protetor:
            proc = subprocess.run(
                [protetor, "lock"], text=True, capture_output=True,
                timeout=10, check=False,
            )
            if proc.returncode == 0:
                return _resultado("Tela bloqueada.")
        return _resultado(erro="Não encontrei um método de bloqueio disponível.", ok=False)
    executavel = shutil.which("systemctl")
    if not executavel:
        return _resultado(erro="systemctl não encontrado.", ok=False)
    proc = subprocess.run(
        [executavel, "suspend"], text=True, capture_output=True,
        timeout=30, check=False,
    )
    if proc.returncode:
        return _resultado(erro=proc.stderr.strip() or "Suspensão não autorizada pelo sistema.",
                          ok=False, codigo=proc.returncode)
    return _resultado("Sistema suspenso.")


def executar_acao(dados, senha_sudo=None, cfg=None):
    acao = dados.get("acao")
    try:
        if acao == "executar":
            return _executar_comando(dados["comando"], bool(dados.get("sudo")), senha_sudo)
        if acao == "ler":
            return _ler(dados)
        if acao == "listar":
            return _listar(dados)
        if acao == "editar":
            return _editar(dados)
        if acao == "abrir":
            return _abrir(dados)
        if acao == "buscar_nome":
            return _buscar_nome(dados)
        if acao == "buscar_conteudo":
            return _buscar_conteudo(dados)
        if acao == "informacao_sistema":
            return _informacao_sistema(dados)
        if acao in {"bloquear", "suspender"}:
            return _executar_acao_sistema(acao)
    except (OSError, ValueError, subprocess.SubprocessError) as erro:
        return _resultado(erro=f"{type(erro).__name__}: {erro}", ok=False)
    return _resultado(erro=f"ação desconhecida: {acao!r}", ok=False)
