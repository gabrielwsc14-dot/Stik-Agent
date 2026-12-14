#!/usr/bin/env python3
"""Assistente [DEV] — chat + agente + visão + voz + multi-provedor."""

import base64
import copy
import difflib
import json
import mimetypes
import os
import queue
import re
import socket
import shutil
import subprocess
import threading
import time
import tkinter as tk
import uuid
import webbrowser
from contextlib import contextmanager
from tkinter import filedialog, font as tkfont, messagebox, simpledialog

import api_router
import stik_tools as ferramentas
import ui_theme

try:
    import speech_recognition as sr
    TEM_STT = True
except ImportError:
    TEM_STT = False
try:
    import pyttsx3
    TEM_TTS = True
except ImportError:
    TEM_TTS = False

PROVIDERS = api_router.PROVIDERS

HOME = os.path.expanduser("~")
CONFIG = os.path.join(HOME, ".config", "assistente", "config.json")
DADOS = os.path.join(HOME, ".local", "share", "assistente")
ARQ_PERSONALIDADE = os.path.join(DADOS, "personalidade.txt")
ARQ_MEMORIA = os.path.join(DADOS, "memoria.json")
ARQ_LOG = os.path.join(DADOS, "agente.log")
PASTA_CHATS = os.path.join(DADOS, "chats")
SOCKET = os.path.join(os.environ.get("XDG_RUNTIME_DIR", "/tmp"), "assistente-dev.sock")

TITULO_SESSAO = "Sessão atual (não salva)"
TITULO_NOVO = "Novo chat"
MAX_SAIDA = 8000
MAX_SAIDA_INTERFACE = 1800
MAX_ANEXO_TEXTO = 80_000
MAX_ANEXO_IMAGEM = 6_000_000

PROMPT_BASE = (
    "Você é um parceiro direto no Linux. Responda em português, com clareza e no "
    "tamanho necessário; comece pela resposta, não narre passos óbvios nem repita "
    "resultados. Só detalhe quando isso ajudar ou o usuário pedir. Use blocos de "
    "código identificados quando fornecer código ou comandos."
)
PERSONALIDADE_PADRAO = (
    "Amigável, direto e sem enrolação. Explica o essencial e só se aprofunda "
    "quando o usuário pedir."
)
INSTRUCAO_AGENTE = (
    "Você pode usar ferramentas locais no Linux. Quando uma ferramenta for necessária, "
    "responda somente com UM bloco 'agente' contendo um objeto JSON; aguarde o resultado "
    "antes de concluir. Consultas e leituras seguras rodam sem aprovação; edição, "
    "comandos não seguros, sudo e ações críticas exigem aprovação. Nunca invente saídas.\n"
    "```agente\n"
    '{"acao":"buscar_nome","termo":"relatorio","diretorio":"~/Documentos"}\n'
    "```\n"
    "Ações:\n"
    '  {"acao":"executar","comando":"...","sudo":false}\n'
    '  {"acao":"buscar_nome","termo":"...","diretorio":"~"}\n'
    '  {"acao":"buscar_conteudo","termo":"...","diretorio":"~"}\n'
    '  {"acao":"ler","caminho":"...","inicio":1,"linhas":120}\n'
    '  {"acao":"listar","caminho":"..."}\n'
    '  {"acao":"editar","caminho":"...","conteudo":"...","modo":"criar|substituir|append"}\n'
    '  {"acao":"informacao_sistema","categoria":"bateria|disco|processos|rede|resumo"}\n'
    '  {"acao":"abrir","alvo":"firefox"} ou {"acao":"abrir","caminho":"/x.pdf"}\n'
    '  {"acao":"bloquear"} | {"acao":"suspender"} | {"acao":"ver_tela"}\n'
    "Use diretorio para limitar buscas; prefira trechos de arquivo relevantes. "
    "Resuma saídas longas e mencione somente o que responde ao pedido."
)

CATEGORIAS = {
    "estilo": "Estilo de resposta (tom, tamanho, formato)",
    "tecnico": "Preferências técnicas (linguagens, ferramentas, nível)",
    "projetos": "Projetos em que estou trabalhando",
}
INSTRUCAO_APRENDER = (
    "Se, e somente se, a conversa revelar uma preferência DURÁVEL do usuário dentro destas "
    "categorias permitidas: {cats}, termine a resposta com uma última linha no formato "
    "[[LEMBRAR: frase curta]]. É só uma sugestão. Nunca sugira dados pessoais, senhas, "
    "chaves, saúde, finanças ou qualquer coisa fora das categorias."
)

RE_LEMBRAR = re.compile(r"\[\[\s*LEMBRAR\s*:\s*(.+?)\s*\]\]", re.I | re.S)
RE_CERCA = re.compile(r"^(`{3,})[ \t]*([^\n`]*)\n(.*?)(?:^\1`*[ \t]*$|\Z)", re.S | re.M)
RE_INLINE = re.compile(r"(\*\*[^*\n]+\*\*|`[^`\n]+`|(?<!\*)\*[^*\s][^*\n]*\*(?!\*))")
RE_AGENTE = re.compile(r"^(`{3,})[ \t]*agente[ \t]*\n(.*?)\n\1`*[ \t]*$", re.S | re.M)

AJUDA = (
    "Comandos: /lembrar · /memoria · /esquecer <n> · /personalidade · /provedor [id] · "
    "/modelo [id] · /perfil [auto|rapido|pesado] · /agente · /fixo · /ver · "
    "/tempo_real [s] · /falar · /escutar · "
    "/salvar [nome] · /limpar · /ajuda\n"
    "Atalhos: Enter envia · Shift+Enter nova linha · Ctrl+N novo chat · Ctrl+B barra · "
    "Ctrl+L limpa · Ctrl+M microfone · Ctrl+Shift+S ler resposta · Esc esconde\n"
    "Anexos: anexar arquivos · capturar tela · ver tela · falar · voz."
)

FUNDO = ui_theme.BG
FUNDO_CAIXA = ui_theme.SURFACE
FUNDO_CODIGO = ui_theme.CODE_BG
CABECALHO_CODIGO = ui_theme.CODE_HEADER
BORDA = ui_theme.BORDER
TEXTO = ui_theme.TEXT
CINZA = ui_theme.MUTED
DESTAQUE = ui_theme.ACCENT
VERDE = ui_theme.SUCCESS
VERMELHO = ui_theme.ERROR
LARANJA = ui_theme.WARNING


def _ler_json(caminho, padrao):
    try:
        with open(caminho, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return padrao


def _gravar(caminho, conteudo):
    os.makedirs(os.path.dirname(caminho) or ".", exist_ok=True)
    tmp = caminho + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        f.write(conteudo)
    os.chmod(tmp, 0o600)
    os.replace(tmp, caminho)


def _gravar_json(caminho, dados):
    _gravar(caminho, json.dumps(dados, ensure_ascii=False, indent=2))


def detectar_provider(chave):
    if not chave:
        return "ollama"
    for p in ("anthropic", "openrouter", "nvidia", "google", "groq"):
        pref = PROVIDERS[p]["prefixo"]
        if pref and chave.startswith(pref):
            return p
    if chave.startswith("sk-"):
        return "openai"
    return None


def carregar_config():
    d = _ler_json(CONFIG, {})
    cfg = api_router.normalizar_config(d)
    cfg.update({
        "extra": {},
        "lateral": True, "aprender": False, "categorias": list(CATEGORIAS),
        "agente_ativo": True, "agente_max_passos": 5,
        "fixo": True, "tempo_real_segundos": 0, "auto_falar": False,
        "stt_idioma": "pt-BR",
    })
    if isinstance(d, dict):
        if isinstance(d.get("extra"), dict): cfg["extra"] = d["extra"]
        cfg["lateral"] = bool(d.get("lateral", True))
        cfg["aprender"] = bool(d.get("aprender", False))
        if isinstance(d.get("categorias"), list):
            cfg["categorias"] = [c for c in d["categorias"] if c in CATEGORIAS]
        cfg["agente_ativo"] = bool(d.get("agente_ativo", True))
        cfg["fixo"] = bool(d.get("fixo", True))
        cfg["auto_falar"] = bool(d.get("auto_falar", False))
        cfg["stt_idioma"] = d.get("stt_idioma") or "pt-BR"
        try:
            cfg["tempo_real_segundos"] = max(0, min(300, int(d.get("tempo_real_segundos", 0))))
        except (TypeError, ValueError): cfg["tempo_real_segundos"] = 0
        try: cfg["agente_max_passos"] = max(1, min(20, int(d.get("agente_max_passos", 5))))
        except (TypeError, ValueError): cfg["agente_max_passos"] = 5
    return cfg


def salvar_config(**mudancas):
    d = _ler_json(CONFIG, {})
    if not isinstance(d, dict): d = {}
    d.update(mudancas)
    _gravar_json(CONFIG, d)


def ler_personalidade():
    try:
        with open(ARQ_PERSONALIDADE, encoding="utf-8") as f: return f.read()
    except OSError: return PERSONALIDADE_PADRAO


def salvar_personalidade(texto): _gravar(ARQ_PERSONALIDADE, texto.strip() + "\n")


def log_agente(msg):
    try:
        os.makedirs(DADOS, exist_ok=True)
        with open(ARQ_LOG, "a", encoding="utf-8") as f:
            f.write(f"[{time.strftime('%Y-%m-%d %H:%M:%S')}] {msg}\n")
    except OSError: pass


class Memoria:
    def __init__(self):
        itens = _ler_json(ARQ_MEMORIA, [])
        self.itens = ([i for i in itens if isinstance(i, dict) and i.get("texto")]
                      if isinstance(itens, list) else [])
    def salvar(self): _gravar_json(ARQ_MEMORIA, self.itens)
    def adicionar(self, texto):
        self.itens.append({"texto": texto.strip(), "criado": time.time()}); self.salvar()
    def remover(self, n):
        item = self.itens.pop(n - 1); self.salvar(); return item


class Chats:
    def __init__(self):
        self.cache = {}
        self._sessao_arquivo = os.path.join(PASTA_CHATS, "_sessao.json")
        try: nomes = os.listdir(PASTA_CHATS)
        except OSError: nomes = []
        for nome in nomes:
            if not nome.endswith(".json") or nome == "_sessao.json": continue
            c = _ler_json(os.path.join(PASTA_CHATS, nome), None)
            if isinstance(c, dict) and isinstance(c.get("mensagens"), list):
                c["id"] = nome[:-5]
                c.setdefault("titulo", "Chat sem nome")
                c.setdefault("atualizado", 0)
                self.cache[c["id"]] = c
    def _arquivo(self, id_): return os.path.join(PASTA_CHATS, id_ + ".json")
    def criar(self, titulo, mensagens=None):
        agora = time.time()
        c = {"id": uuid.uuid4().hex[:12], "titulo": titulo, "criado": agora,
             "atualizado": agora, "mensagens": list(mensagens or [])}
        self.cache[c["id"]] = c; self.salvar(c); return c
    def salvar(self, c):
        c["atualizado"] = time.time()
        _gravar_json(self._arquivo(c["id"]), c)
    def excluir(self, id_):
        self.cache.pop(id_, None)
        try: os.remove(self._arquivo(id_))
        except OSError: pass
    def buscar(self, termo=""):
        todos = sorted(self.cache.values(), key=lambda c: c.get("atualizado", 0), reverse=True)
        termo = termo.strip().lower()
        if not termo: return todos
        return [c for c in todos if termo in c["titulo"].lower()
                or any(termo in str(m.get("content", "")).lower() for m in c["mensagens"])]
    def salvar_sessao(self, mensagens):
        if not mensagens:
            try: os.remove(self._sessao_arquivo)
            except OSError: pass
            return
        _gravar_json(self._sessao_arquivo, {"mensagens": mensagens,
                                            "atualizado": time.time()})
    def carregar_sessao(self):
        d = _ler_json(self._sessao_arquivo, None)
        if isinstance(d, dict) and isinstance(d.get("mensagens"), list):
            return d["mensagens"]
        return []


def limitar_historico(mensagens, max_msgs=20, max_chars=24000):
    recorte = mensagens[-max_msgs:]
    while len(recorte) > 1 and sum(len(m["content"]) for m in recorte) > max_chars:
        recorte = recorte[1:]
    return recorte


def _captura_xfce(caminho):
    pasta = os.path.dirname(caminho) or "/tmp"
    antes = set(os.listdir(pasta))
    try:
        subprocess.run(["xfce4-screenshooter", "-f", "-s", pasta],
                       check=True, capture_output=True, timeout=15)
    except (FileNotFoundError, subprocess.CalledProcessError, subprocess.TimeoutExpired):
        return False
    novos = [f for f in (set(os.listdir(pasta)) - antes) if f.lower().endswith(".png")]
    if not novos: return False
    origem = os.path.join(pasta, max(novos,
        key=lambda f: os.path.getmtime(os.path.join(pasta, f))))
    try:
        if os.path.exists(caminho): os.remove(caminho)
        os.replace(origem, caminho); return True
    except OSError: return False


def capturar_tela():
    caminho = "/tmp/assistente_screenshot.png"
    sess = os.environ.get("XDG_SESSION_TYPE", "").lower()
    if "wayland" in sess:
        tentativas = [["grim", caminho], ["gnome-screenshot", "-f", caminho],
                      ["spectacle", "-b", "-n", "-o", caminho]]
    else:
        tentativas = [["scrot", "-o", caminho], ["import", "-window", "root", caminho],
                      ["maim", caminho], ["gnome-screenshot", "-f", caminho],
                      ["mate-screenshot", "-f", caminho],
                      ["spectacle", "-b", "-n", "-o", caminho]]
    for cmd in tentativas:
        try:
            subprocess.run(cmd, check=True, capture_output=True, timeout=15)
            if os.path.exists(caminho) and os.path.getsize(caminho) > 0:
                return caminho
        except (FileNotFoundError, subprocess.CalledProcessError, subprocess.TimeoutExpired):
            continue
    if _captura_xfce(caminho): return caminho
    return None


def ler_arquivo_para_anexo(caminho):
    try: tam = os.path.getsize(caminho)
    except OSError: return None
    nome = os.path.basename(caminho)
    if tam == 0:
        return {"tipo": "texto", "nome": nome, "conteudo": "", "tamanho": 0}
    if tam <= MAX_ANEXO_TEXTO:
        try:
            with open(caminho, encoding="utf-8") as f:
                return {"tipo": "texto", "nome": nome, "conteudo": f.read(), "tamanho": tam}
        except (UnicodeDecodeError, OSError): pass
    mime, _ = mimetypes.guess_type(nome)
    if mime and mime.startswith("image/") and tam <= MAX_ANEXO_IMAGEM:
        try:
            with open(caminho, "rb") as f:
                b64 = base64.b64encode(f.read()).decode()
            return {"tipo": "imagem", "nome": nome, "b64": b64,
                    "mime": mime, "tamanho": tam}
        except OSError: pass
    return {"tipo": "binario", "nome": nome, "tamanho": tam}


def escolher_arquivos(titulo="Escolha arquivos"):
    if shutil.which("zenity"):
        try:
            r = subprocess.run(
                ["zenity", "--file-selection", "--multiple",
                 "--separator=\n", f"--title={titulo}"],
                capture_output=True, text=True, timeout=300)
            if r.returncode == 0 and r.stdout.strip():
                return [c for c in r.stdout.strip().split("\n") if c]
            return []
        except (subprocess.TimeoutExpired, OSError): pass
    return list(filedialog.askopenfilenames(title=titulo))


def _captura_do_buffer(max_idade=5.0):
    caminho = "/tmp/assistente_ultimo.png"
    try:
        if os.path.exists(caminho) and (time.time() - os.path.getmtime(caminho)) <= max_idade:
            return caminho
    except OSError: pass
    return None


def _exec_ver_tela(cfg=None):
    if cfg and not api_router.selecionar_candidatos(
        cfg, cfg.get("perfil", "auto"), [{
            "role": "user",
            "content": [{"type": "image_url", "image_url": {"url": "data:image/png;base64,"}}],
        }],
    ):
        return {"ok": False,
                "erro": "nenhum provedor configurado aceita imagens"}
    max_idade = 5.0
    if cfg:
        intervalo = int(cfg.get("tempo_real_segundos", 0))
        if intervalo > 0:
            max_idade = max(5.0, intervalo * 1.5)
    caminho = _captura_do_buffer(max_idade) or capturar_tela()
    if not caminho:
        return {"ok": False, "erro": "não consegui capturar a tela"}
    a = ler_arquivo_para_anexo(caminho)
    if not a or a["tipo"] != "imagem":
        return {"ok": False, "erro": "captura falhou ou não é imagem"}
    return {"ok": True, "saida": "screenshot anexado à conversa",
            "imagem": {"b64": a["b64"], "mime": a["mime"], "nome": "screenshot.png"}}


def diff_texto(antigo, novo, nome="arquivo"):
    linhas = difflib.unified_diff(antigo.splitlines(keepends=True),
                                  novo.splitlines(keepends=True),
                                  fromfile=f"a/{nome}", tofile=f"b/{nome}")
    return "".join(linhas)[:MAX_SAIDA]


class App:
    def __init__(self):
        self.cfg = carregar_config()
        self.memoria = Memoria(); self.chats = Chats()
        self.roteador_api = api_router.ApiRouter()
        self.fila = queue.Queue()
        self.ocupado = False; self.resposta = ""; self._mostrado = 0
        self.fonte_resposta = None
        self.blocos = []; self.janelas = []; self.anexos = []
        self.sessao = {"id": None, "titulo": TITULO_SESSAO,
                       "mensagens": self.chats.carregar_sessao()}
        self.atual = self.sessao
        self.itens_lista = []; self._silencio_lista = False
        self.t_inicio = 0.0; self.t_primeira = 0.0
        self.n_trechos = 0; self.n_raciocinio = 0
        self.janela_cfg = None; self.agente_passos = 0
        self._parar_tempo_real = threading.Event()
        self._encerrando = threading.Event()
        self._tts_lock = threading.Lock()
        self._tts_engine = None
        self._falando = False; self._escutando = False

        self.root = tk.Tk()
        self.root.title("Stik Agent")
        ui_theme.configure(self.root)
        self.root.attributes("-topmost", self.cfg.get("fixo", True))
        largura, altura = 980, 640
        x = (self.root.winfo_screenwidth() - largura) // 2
        y = self.root.winfo_screenheight() // 8
        self.root.geometry(f"{largura}x{altura}+{x}+{y}")
        self.root.minsize(560, 400)

        if (not self._tem_chave_remota() and self.cfg["provider"] != "ollama"):
            self.root.withdraw()
            self._pedir_chave_inicial()

        self.montar_interface()
        self.root.protocol("WM_DELETE_WINDOW", self.esconder)
        self.root.bind("<Escape>", lambda e: self.esconder())
        atalhos = {"<Control-l>": self.limpar, "<Control-b>": self.alternar_lateral,
                   "<Control-n>": self.novo_chat, "<Control-m>": self.escutar_voz,
                   "<Control-Shift-S>": self.falar_ultima}
        for seq, func in atalhos.items():
            for w in (self.root, self.entrada):
                w.bind(seq, lambda e, f=func: (f(), "break")[1])
        self.atualizar_lista(); self.render_historico()
        self.root.after(50, self.processar_fila)
        self.root.after(200, self._tic)
        self.mostrar()

    def _pedir_chave_inicial(self):
        msg = ("Cole sua chave de API.\n\n"
               "O prefixo identifica o provedor:\n"
               "  nvapi-    -> NVIDIA\n"
               "  AIza      -> Google Gemini\n"
               "  sk-ant-   -> Anthropic Claude\n"
               "  sk-or-    -> OpenRouter\n"
               "  gsk_      -> Groq\n"
               "  sk-       -> OpenAI / DeepSeek\n"
               "  (vazio)   -> Ollama local\n\n"
               "Chave:")
        chave = simpledialog.askstring("Stik Agent", msg, parent=self.root)
        if not chave or not chave.strip(): return
        chave = chave.strip()
        prov = detectar_provider(chave)
        if prov is None:
            lista = "\n".join(f"  {k}  ({v['nome']})" for k, v in PROVIDERS.items())
            prov = simpledialog.askstring("Stik Agent",
                f"Não reconheci o prefixo. Digite o provedor:\n\n{lista}",
                initialvalue="nvidia", parent=self.root)
            prov = (prov or "nvidia").strip().lower()
        if prov not in PROVIDERS: prov = "nvidia"
        self.cfg["provider"] = prov
        self.cfg["chaves"][prov] = chave
        self.cfg["modelos"].setdefault(prov, PROVIDERS[prov]["modelo_padrao"])
        salvar_config(provider=prov, chaves=self.cfg["chaves"],
                      modelos=self.cfg["modelos"])

    def obter_chave(self):
        return self.cfg["chaves"].get(self.cfg["provider"], "")
    def _tem_chave_remota(self):
        return any(
            self.cfg["chaves"].get(provider)
            for provider in PROVIDERS if provider != "ollama"
        )
    def obter_modelo(self):
        p = self.cfg["provider"]
        perfil = self.cfg.get("perfil", "auto")
        perfil_modelo = perfil if perfil in {"rapido", "pesado"} else "rapido"
        return (
            self.cfg["modelos_perfil"].get(perfil_modelo, {}).get(p)
            or self.cfg["modelos"].get(p)
            or PROVIDERS[p]["modelos_perfil"].get(perfil_modelo)
            or PROVIDERS[p]["modelo_padrao"]
        )
    def obter_url(self):
        p = self.cfg["provider"]
        base = PROVIDERS[p]["base_url"].rstrip("/")
        return base + ("/messages" if PROVIDERS[p]["formato"] == "anthropic"
                       else "/chat/completions")

    def _config_api_snapshot(self):
        cfg = api_router.normalizar_config(self.cfg)
        cfg["chaves"] = dict(cfg["chaves"])
        cfg["modelos"] = dict(cfg["modelos"])
        cfg["modelos_perfil"] = {
            perfil: dict(modelos)
            for perfil, modelos in cfg["modelos_perfil"].items()
        }
        cfg["roteador"] = copy.deepcopy(cfg["roteador"])
        return cfg

    def _botao(self, pai, texto, comando, destaque=False):
        return tk.Button(pai, text=texto, command=comando, relief="flat", bd=0,
            cursor="hand2", bg=DESTAQUE if destaque else BORDA,
            fg=FUNDO if destaque else TEXTO, activebackground=TEXTO, activeforeground=FUNDO,
            padx=10, pady=4, font=("DejaVu Sans", 9, "bold" if destaque else "normal"),
            highlightthickness=0)

    def montar_interface(self):
        self.f_ui = ("DejaVu Sans", 11)
        self.f_mono = tkfont.Font(family="DejaVu Sans Mono", size=10)
        topo = tk.Frame(self.root, bg=FUNDO); topo.pack(fill="x", padx=16, pady=(12, 8))
        self._botao(topo, "☰  Chats", self.alternar_lateral).pack(side="left")
        self.lbl_titulo = tk.Label(topo, text="", bg=FUNDO, fg=TEXTO, anchor="w",
                                   font=("DejaVu Sans", 11, "bold"))
        self.lbl_titulo.pack(side="left", padx=12, fill="x", expand=True)
        self.lbl_roteador = tk.Label(
            topo, text="", bg=FUNDO, fg=DESTAQUE, anchor="e",
            font=("DejaVu Sans", 9),
        )
        self.lbl_roteador.pack(side="right", padx=(8, 12))
        self.btn_pers = self._botao(topo, "⚙  Configurações", self.abrir_config)
        self.btn_pers.pack(side="right")
        self.btn_salvar = self._botao(topo, "Salvar como chat", self.salvar_sessao)

        self.corpo = tk.Frame(self.root, bg=FUNDO)
        self.corpo.pack(fill="both", expand=True, padx=16, pady=(0, 6))

        self.lateral = tk.Frame(self.corpo, bg=FUNDO_CAIXA, width=230)
        self.lateral.pack_propagate(False)
        self._botao(self.lateral, "+  Novo chat", self.novo_chat, destaque=True).pack(
            fill="x", padx=8, pady=(8, 6))
        tk.Label(self.lateral, text="Buscar chats", bg=FUNDO_CAIXA, fg=CINZA,
                 font=("DejaVu Sans", 8), anchor="w").pack(fill="x", padx=10)
        self.var_busca = tk.StringVar()
        self.var_busca.trace_add("write", lambda *a: self.atualizar_lista())
        self.busca = tk.Entry(self.lateral, textvariable=self.var_busca, bg=FUNDO, fg=TEXTO,
                              bd=0, insertbackground=TEXTO, highlightthickness=1,
                              highlightbackground=BORDA, highlightcolor=DESTAQUE,
                              font=("DejaVu Sans", 10))
        self.busca.pack(fill="x", padx=8, pady=(2, 6), ipady=4)
        quadro_lista = tk.Frame(self.lateral, bg=FUNDO_CAIXA)
        quadro_lista.pack(fill="both", expand=True, padx=8)
        sb = tk.Scrollbar(quadro_lista); sb.pack(side="right", fill="y")
        self.lista = tk.Listbox(quadro_lista, bg=FUNDO_CAIXA, fg=TEXTO,
            selectbackground=BORDA, selectforeground=TEXTO, activestyle="none", bd=0,
            highlightthickness=0, exportselection=False, font=("DejaVu Sans", 10),
            yscrollcommand=sb.set)
        self.lista.pack(side="left", fill="both", expand=True)
        sb.config(command=self.lista.yview)
        self.lista.bind("<<ListboxSelect>>", self._ao_selecionar)
        self.lista.bind("<Button-3>", self._menu_contexto)
        self.lista.bind("<Double-Button-1>", lambda e: self.renomear_chat())
        self.lista.bind("<F2>", lambda e: self.renomear_chat())
        linha_btn = tk.Frame(self.lateral, bg=FUNDO_CAIXA)
        linha_btn.pack(fill="x", padx=8, pady=8)
        self._botao(linha_btn, "Renomear", self.renomear_chat).pack(
            side="left", expand=True, fill="x")
        self._botao(linha_btn, "Excluir", self.excluir_chat).pack(
            side="left", expand=True, fill="x", padx=(6, 0))
        self.menu = tk.Menu(self.root, tearoff=0, bg=FUNDO_CAIXA, fg=TEXTO,
                            activebackground=BORDA, activeforeground=TEXTO)
        self.menu.add_command(label="Renomear", command=self.renomear_chat)
        self.menu.add_command(label="Excluir", command=self.excluir_chat)

        self.principal = tk.Frame(self.corpo, bg=FUNDO)
        self.principal.pack(side="left", fill="both", expand=True)
        if self.cfg["lateral"]:
            self.lateral.pack(side="left", fill="y", padx=(0, 10), before=self.principal)

        quadro = tk.Frame(self.principal, bg=FUNDO)
        quadro.pack(fill="both", expand=True, pady=(0, 6))
        barra = tk.Scrollbar(quadro); barra.pack(side="right", fill="y")
        self.chat = tk.Text(quadro, wrap="word", bg=FUNDO, fg=TEXTO, font=self.f_ui,
            bd=0, height=1, highlightthickness=0, padx=6, pady=6, state="disabled",
            yscrollcommand=barra.set, cursor="arrow")
        self.chat.pack(side="left", fill="both", expand=True)
        barra.config(command=self.chat.yview)
        self.chat.bind("<Configure>", lambda e: self.root.after_idle(self._ajustar_blocos))
        self._tags()
        self._atualizar_status_topo()

        self.anexos_frame = tk.Frame(self.principal, bg=FUNDO)
        self.anexos_frame.pack(fill="x")
        barra_anexos = tk.Frame(self.principal, bg=FUNDO)
        barra_anexos.pack(fill="x", pady=(0, 4))
        self._botao(barra_anexos, "Anexar arquivos", self.anexar_arquivos).pack(side="left")
        self._botao(barra_anexos, "Capturar tela", self.capturar_e_anexar).pack(
            side="left", padx=4)
        self._botao(barra_anexos, "Ver tela", self.ver_tela_agora).pack(
            side="left", padx=4)
        self.btn_mic = self._botao(barra_anexos,
            "Falar" if TEM_STT else "(STT off)", self.escutar_voz)
        self.btn_mic.pack(side="left", padx=4)
        if not TEM_STT: self.btn_mic.config(state="disabled")
        self.btn_fal = self._botao(barra_anexos,
            "Ler resposta" if TEM_TTS else "(TTS off)", self.falar_ultima)
        self.btn_fal.pack(side="left", padx=4)
        if not TEM_TTS: self.btn_fal.config(state="disabled")

        self.entrada = tk.Text(self.principal, height=3, wrap="word", bg=FUNDO_CAIXA,
            fg=TEXTO, insertbackground=TEXTO, font=self.f_ui, bd=0, highlightthickness=1,
            highlightbackground=FUNDO_CAIXA, highlightcolor=DESTAQUE, padx=8, pady=8)
        self.entrada.pack(fill="x", pady=(0, 4))
        self.entrada.bind("<Return>", self.enviar)
        self.entrada.bind("<Shift-Return>", lambda e: None)

        rodape = tk.Frame(self.root, bg=FUNDO)
        rodape.pack(fill="x", padx=14, pady=(0, 8))
        self.lbl_dica = tk.Label(rodape, text="Enter envia · /ajuda mostra os comandos",
            bg=FUNDO, fg=CINZA, font=("DejaVu Sans", 9), anchor="w")
        self.lbl_dica.pack(side="left")
        self.lbl_stats = tk.Label(rodape, text="", bg=FUNDO, fg=CINZA,
                                  font=("DejaVu Sans", 9), anchor="e")
        self.lbl_stats.pack(side="right")

    def _tags(self):
        c, fam = self.chat, "DejaVu Sans"
        c.tag_config("rotulo", foreground=DESTAQUE, font=(fam, 9, "bold"))
        c.tag_config("voce", foreground=VERDE)
        c.tag_config("ia", foreground=TEXTO)
        c.tag_config("erro", foreground=VERMELHO)
        c.tag_config("dica", foreground=CINZA, font=(fam, 9, "italic"))
        c.tag_config("ferramenta", foreground=LARANJA, font=(fam, 10))
        c.tag_config("negrito", font=(fam, 11, "bold"))
        c.tag_config("italico", font=(fam, 11, "italic"))
        c.tag_config("codigo_inline", font=("DejaVu Sans Mono", 10),
                     background="#313244", foreground=LARANJA)
        c.tag_config("titulo", font=(fam, 13, "bold"), foreground=DESTAQUE)
        c.tag_config("lista", lmargin1=10, lmargin2=26)
        c.tag_config("citacao", foreground=CINZA, lmargin1=14, lmargin2=14,
                     font=(fam, 11, "italic"))
        c.tag_config("tabela", font=("DejaVu Sans Mono", 10))

    def mostrar(self):
        self.root.deiconify(); self.root.lift(); self.root.focus_force()
        self.entrada.focus_set()
        threading.Thread(target=self.roteador_api.aquecer, args=(self.obter_url(),),
                         daemon=True).start()

    def _atualizar_status_topo(self, fonte=None):
        provider = fonte.get("nome") if fonte else PROVIDERS[self.cfg["provider"]]["nome"]
        modelo = fonte.get("modelo") if fonte else self.obter_modelo()
        perfil = fonte.get("perfil") if fonte else self.cfg.get("perfil", "auto")
        status_agente = "agente ativo" if self.cfg.get("agente_ativo") else "chat"
        fallback = " · fallback" if fonte and fonte.get("fallback") else ""
        if hasattr(self, "lbl_roteador"):
            self.lbl_roteador.config(
                text=f"{provider} · {modelo} · {perfil} · {status_agente}{fallback}"
            )
    def esconder(self): self.root.withdraw()
    def alternar(self):
        if self.root.state() == "withdrawn": self.mostrar()
        else: self.esconder()
    def alternar_lateral(self):
        if self.lateral.winfo_ismapped():
            self.lateral.pack_forget(); self.cfg["lateral"] = False
        else:
            self.lateral.pack(side="left", fill="y", padx=(0, 10), before=self.principal)
            self.cfg["lateral"] = True
        salvar_config(lateral=self.cfg["lateral"]); self.entrada.focus_set()

    @contextmanager
    def _editar(self):
        self.chat.config(state="normal")
        try: yield
        finally: self.chat.config(state="disabled")
    def escrever(self, texto, tag):
        with self._editar(): self.chat.insert("end", texto, tag)
        self.chat.see("end")
    def nota(self, texto): self.escrever(texto + "\n\n", "dica")
    def _nova_linha(self):
        if self.chat.index("end-1c") != self.chat.index("end-1c linestart"):
            self.chat.insert("end", "\n")
    def _limpar_chat(self):
        for w in self.janelas + [b["quadro"] for b in self.blocos]:
            try: w.destroy()
            except tk.TclError: pass
        self.janelas.clear(); self.blocos.clear()
        with self._editar(): self.chat.delete("1.0", "end")

    def _render_md(self, texto):
        pos = 0
        for m in RE_CERCA.finditer(texto):
            self._trecho_md(texto[pos:m.start()])
            self._bloco_codigo(m.group(3).rstrip("\n"), m.group(2).strip())
            pos = m.end()
        self._trecho_md(texto[pos:])
    def _trecho_md(self, trecho):
        trecho = trecho.strip("\n")
        if not trecho.strip(): return
        self._nova_linha()
        linhas = trecho.split("\n")
        for i, linha in enumerate(linhas):
            m_tit = re.match(r"^#{1,6}\s+(.*)$", linha)
            m_lis = re.match(r"^(\s*)[-*+]\s+(.+)$", linha)
            m_num = re.match(r"^(\s*\d+[.)])\s+(.+)$", linha)
            m_cit = re.match(r"^>\s?(.*)$", linha)
            if m_tit: self._inline(m_tit.group(1), ("titulo",))
            elif m_lis:
                self.chat.insert("end", m_lis.group(1) + "•  ", ("ia", "lista"))
                self._inline(m_lis.group(2), ("ia", "lista"))
            elif m_num:
                self.chat.insert("end", m_num.group(1) + " ", ("ia", "lista"))
                self._inline(m_num.group(2), ("ia", "lista"))
            elif m_cit: self._inline(m_cit.group(1), ("citacao",))
            elif re.match(r"^\s*([-*_])\1{2,}\s*$", linha):
                self.chat.insert("end", "-" * 40, ("dica",))
            elif linha.lstrip().startswith("|"):
                self.chat.insert("end", linha, ("ia", "tabela"))
            else: self._inline(linha, ("ia",))
            if i < len(linhas) - 1: self.chat.insert("end", "\n")
    def _inline(self, texto, base):
        for p in RE_INLINE.split(texto):
            if not p: continue
            if p.startswith("**") and p.endswith("**") and len(p) > 4:
                self.chat.insert("end", p[2:-2], base + ("negrito",))
            elif p.startswith("`") and p.endswith("`") and len(p) > 2:
                self.chat.insert("end", p[1:-1], base + ("codigo_inline",))
            elif p.startswith("*") and p.endswith("*") and len(p) > 2:
                self.chat.insert("end", p[1:-1], base + ("italico",))
            else: self.chat.insert("end", p, base)
    def _bloco_codigo(self, codigo, linguagem):
        self._nova_linha()
        quadro = tk.Frame(self.chat, bg=FUNDO_CODIGO, highlightthickness=1,
                          highlightbackground=BORDA)
        cab = tk.Frame(quadro, bg=CABECALHO_CODIGO); cab.pack(fill="x")
        tk.Label(cab, text=linguagem or "código", bg=CABECALHO_CODIGO, fg=CINZA,
                 font=("DejaVu Sans", 9)).pack(side="left", padx=8, pady=3)
        btn = tk.Button(cab, text="Copiar", relief="flat", bd=0, cursor="hand2",
            bg=BORDA, fg=TEXTO, activebackground=TEXTO, activeforeground=FUNDO,
            font=("DejaVu Sans", 9), padx=8, pady=1, highlightthickness=0)
        btn.pack(side="right", padx=6, pady=3)
        txt = tk.Text(quadro, wrap="char", height=1, width=40, bg=FUNDO_CODIGO, fg=TEXTO,
            font=self.f_mono, bd=0, highlightthickness=0, padx=10, pady=8,
            cursor="arrow", insertbackground=TEXTO)
        txt.insert("1.0", codigo); txt.config(state="disabled"); txt.pack(fill="x")
        def copiar():
            self.root.clipboard_clear(); self.root.clipboard_append(codigo)
            self.root.update_idletasks(); btn.config(text="Copiado")
            def voltar():
                try: btn.config(text="Copiar")
                except tk.TclError: pass
            self.root.after(1500, voltar)
        btn.config(command=copiar)
        for w in (quadro, cab, txt):
            w.bind("<Button-4>", self._rolar); w.bind("<Button-5>", self._rolar)
            w.bind("<MouseWheel>", self._rolar)
        self.blocos.append({"quadro": quadro, "txt": txt, "codigo": codigo, "btn": btn})
        self.chat.window_create("end-1c", window=quadro, padx=4, pady=6)
        self.chat.insert("end", "\n"); self._ajustar_blocos()
    def _rolar(self, e):
        if getattr(e, "num", 0) == 4 or getattr(e, "delta", 0) > 0:
            self.chat.yview_scroll(-3, "units")
        else: self.chat.yview_scroll(3, "units")
        return "break"
    def _ajustar_blocos(self):
        if not self.blocos: return
        largura = self.chat.winfo_width()
        cw = max(1, self.f_mono.measure("0"))
        cols = max(20, (largura - 70) // cw)
        for b in self.blocos:
            try:
                b["txt"].config(width=cols)
                linhas = sum(max(1, -(-len(l.expandtabs(4)) // cols))
                             for l in b["codigo"].split("\n"))
                b["txt"].config(height=linhas)
            except tk.TclError: pass

    def _atualizar_anexos(self):
        for w in self.anexos_frame.winfo_children(): w.destroy()
        for i, a in enumerate(self.anexos):
            chip = tk.Frame(self.anexos_frame, bg=FUNDO_CAIXA, highlightthickness=1,
                            highlightbackground=BORDA)
            chip.pack(side="left", padx=(0, 4), pady=(0, 4))
            icone = {"texto": "[T]", "imagem": "[I]", "binario": "[B]"}.get(a["tipo"], "[?]")
            tk.Label(chip, text=f"{icone} {a['nome']}", bg=FUNDO_CAIXA, fg=TEXTO,
                     font=("DejaVu Sans", 9)).pack(side="left", padx=(6, 2), pady=2)
            x = tk.Label(chip, text="x", bg=FUNDO_CAIXA, fg=CINZA, cursor="hand2",
                         font=("DejaVu Sans", 9, "bold"))
            x.pack(side="left", padx=(2, 6))
            x.bind("<Button-1>", lambda e, idx=i: self._remover_anexo(idx))
    def _remover_anexo(self, i):
        if 0 <= i < len(self.anexos):
            self.anexos.pop(i); self._atualizar_anexos()

    def anexar_arquivos(self):
        caminhos = escolher_arquivos()
        for c in caminhos:
            a = ler_arquivo_para_anexo(c)
            if a is None:
                self.nota(f"Não consegui ler: {c}"); continue
            if a["tipo"] == "texto" and a["tamanho"] > MAX_ANEXO_TEXTO:
                self.nota(f"{a['nome']}: muito grande ({a['tamanho']} bytes), truncado.")
                a["conteudo"] = a["conteudo"][:MAX_ANEXO_TEXTO]
            self.anexos.append(a)
        self._atualizar_anexos()
        self.entrada.focus_set()

    def capturar_e_anexar(self):
        self.escrever("Capturando tela...\n", "dica")
        threading.Thread(target=self._capturar_thread, daemon=True).start()
    def _capturar_thread(self):
        caminho = capturar_tela()
        self.fila.put(("screenshot", caminho))
    def _processar_screenshot(self, caminho):
        if not caminho:
            self.nota("Não consegui capturar a tela.")
            return
        a = ler_arquivo_para_anexo(caminho)
        if a and a["tipo"] == "imagem":
            a["nome"] = "screenshot.png"
            self.anexos.append(a); self._atualizar_anexos()
            self.nota(f"Tela capturada ({a['tamanho']} bytes).")
        else:
            self.nota("Captura falhou.")

    def ver_tela_agora(self):
        if self.ocupado:
            self.nota("Espere a resposta atual terminar."); return
        max_idade = 5.0
        intervalo = int(self.cfg.get("tempo_real_segundos", 0))
        if intervalo > 0:
            max_idade = max(5.0, intervalo * 1.5)
        caminho = _captura_do_buffer(max_idade) or capturar_tela()
        if not caminho:
            self.nota("Não consegui capturar a tela."); return
        a = ler_arquivo_para_anexo(caminho)
        if not a or a["tipo"] != "imagem":
            self.nota("Captura falhou."); return
        a["nome"] = "screenshot.png"
        self.anexos.append(a); self._atualizar_anexos()
        self.entrada.delete("1.0", "end")
        self.entrada.insert("1.0", "Olhe a minha tela agora e diga o que vê.")
        self.enviar()

    def escutar_voz(self):
        if not TEM_STT:
            self.nota("STT não instalado.")
            return
        if self._escutando:
            self.nota("Já estou escutando..."); return
        self._escutando = True
        self.btn_mic.config(text="...", bg=VERMELHO, fg=FUNDO)
        self.escrever("Escutando... fale agora.\n", "dica")
        threading.Thread(target=self._escutar_thread, daemon=True).start()
    def _escutar_thread(self):
        rec = sr.Recognizer()
        try:
            with sr.Microphone() as fonte:
                rec.adjust_for_ambient_noise(fonte, duration=0.5)
                audio = rec.listen(fonte, timeout=8, phrase_time_limit=20)
            texto = rec.recognize_google(audio, language=self.cfg.get("stt_idioma", "pt-BR"))
            self.fila.put(("voz", texto))
        except sr.WaitTimeoutError:
            self.fila.put(("voz_erro", "Ninguém falou (timeout)."))
        except sr.UnknownValueError:
            self.fila.put(("voz_erro", "Não entendi o que você disse."))
        except sr.RequestError as e:
            self.fila.put(("voz_erro", f"Erro no Google: {e}"))
        except Exception as e:
            self.fila.put(("voz_erro", f"Erro: {e}"))
    def _processar_voz(self, texto):
        self._escutando = False
        self.btn_mic.config(text="Falar", bg=BORDA, fg=TEXTO)
        self.entrada.delete("1.0", "end")
        self.entrada.insert("1.0", texto)
        self.entrada.focus_set()
        self.enviar()
    def _erro_voz(self, msg):
        self._escutando = False
        self.btn_mic.config(text="Falar", bg=BORDA, fg=TEXTO)
        self.nota(msg)

    def _pegar_ultima_resposta(self):
        for m in reversed(self.atual["mensagens"]):
            if m.get("role") == "assistant" and m.get("content"):
                return m["content"]
        return ""
    def _limpar_md_para_fala(self, texto):
        t = RE_CERCA.sub(lambda m: " bloco de código. ", texto)
        t = re.sub(r"[*_`#>|]", " ", t)
        t = re.sub(r"\s+", " ", t)
        return t.strip()
    def falar_ultima(self):
        if not TEM_TTS:
            self.nota("TTS não instalado.")
            return
        texto = self._pegar_ultima_resposta()
        if not texto:
            self.nota("Nada para ler ainda."); return
        self._falar_async(self._limpar_md_para_fala(texto))
    def _falar_async(self, texto):
        if self._falando or self._encerrando.is_set(): return
        self._falando = True
        self.btn_fal.config(text="...", bg=VERDE, fg=FUNDO)
        threading.Thread(target=self._falar_thread, args=(texto,), daemon=True).start()
    def _falar_thread(self, texto):
        engine = None
        try:
            if self._encerrando.is_set():
                return
            engine = pyttsx3.init()
            with self._tts_lock:
                if self._encerrando.is_set():
                    engine.stop()
                    return
                self._tts_engine = engine
            engine.setProperty("rate", 170)
            for v in engine.getProperty("voices"):
                if "pt" in (v.id + " " + v.name).lower() or \
                   "brazil" in (v.id + " " + v.name).lower():
                    engine.setProperty("voice", v.id); break
            engine.say(texto)
            engine.runAndWait()
        except Exception as e:
            if not self._encerrando.is_set():
                self.fila.put(("voz_erro", f"Falha ao falar: {e}"))
        finally:
            if engine is not None:
                try:
                    engine.stop()
                except ReferenceError:
                    pass
                except Exception as e:
                    log_agente(f"Falha ao encerrar síntese de voz: {e}")
                finally:
                    with self._tts_lock:
                        if self._tts_engine is engine:
                            self._tts_engine = None
            if not self._encerrando.is_set():
                self.fila.put(("fim_fala", None))
    def _fim_fala(self):
        self._falando = False
        if not self._encerrando.is_set() and self.btn_fal.winfo_exists():
            self.btn_fal.config(text="Ler resposta", bg=BORDA, fg=TEXTO)

    def _encerrar_sintese_voz(self):
        self._encerrando.set()
        with self._tts_lock:
            engine = self._tts_engine
        if engine is not None:
            try:
                engine.stop()
            except ReferenceError:
                pass
            except Exception as e:
                log_agente(f"Falha ao interromper síntese de voz: {e}")

    def _card_acao(self, d):
        valido, erro = ferramentas.validar_acao(d)
        quadro = tk.Frame(self.chat, bg=FUNDO_CAIXA, highlightthickness=1,
                          highlightbackground=BORDA)
        tk.Label(quadro, text="Ação proposta pelo assistente", bg=FUNDO_CAIXA,
                 fg=DESTAQUE, font=("DejaVu Sans", 10, "bold"), anchor="w"
                 ).pack(fill="x", padx=8, pady=(6, 2))
        corpo = tk.Frame(quadro, bg=FUNDO_CAIXA); corpo.pack(fill="x", padx=8, pady=(2, 6))
        if not valido:
            tk.Label(corpo, text=f"Ação inválida: {erro}", bg=FUNDO_CAIXA, fg=VERMELHO,
                     wraplength=520, justify="left", anchor="w",
                     font=("DejaVu Sans", 10)).pack(fill="x")
            self.janelas.append(quadro)
            with self._editar():
                self._nova_linha()
                self.chat.window_create("end-1c", window=quadro, padx=4, pady=2)
                self.chat.insert("end", "\n\n")
            self.chat.see("end")
            self.atual["mensagens"].append({"role": "tool",
                "content": "[RESULTADO DA FERRAMENTA]\nação inválida: " + erro})
            self.agente_passo_concluido(continuar=True); return
        if not ferramentas.acao_requer_aprovacao(d):
            threading.Thread(target=self._rodar_acao, args=(d, None), daemon=True).start()
            return
        descricao = ferramentas.resumo_acao(d)
        if d.get("motivo"): descricao += f"\nMotivo: {d['motivo']}"
        if d.get("acao") == "executar" and ferramentas.comando_perigoso(
            d.get("comando", "")
        ):
            descricao += "\nAtenção: comando potencialmente perigoso."
        tk.Label(corpo, text=descricao, bg=FUNDO_CAIXA, fg=TEXTO, wraplength=520,
                 justify="left", anchor="w",
                 font=("DejaVu Sans Mono", 10) if d.get("acao") == "executar"
                 else ("DejaVu Sans", 10)).pack(fill="x")
        botoes = tk.Frame(quadro, bg=FUNDO_CAIXA); botoes.pack(fill="x", padx=8, pady=(0, 8))
        def desativar():
            for b in (b_exec, b_edit, b_canc):
                try: b.config(state="disabled")
                except tk.TclError: pass
        def executar(): desativar(); self._iniciar_execucao(d)
        def cancelar():
            desativar(); self.escrever("[Cancelado pelo usuário]\n\n", "dica")
            self.atual["mensagens"].append({"role": "tool",
                "content": "[RESULTADO DA FERRAMENTA]\nação cancelada pelo usuário."})
            self.agente_passo_concluido(continuar=False)
        def editar_cmd():
            novo = simpledialog.askstring("Editar comando", "Comando:",
                initialvalue=d.get("comando", ""), parent=self.root)
            if novo is None: return
            d["comando"] = novo; desativar(); self._iniciar_execucao(d)
        b_canc = self._botao(botoes, "Cancelar", cancelar)
        b_edit = self._botao(botoes, "Editar", editar_cmd)
        b_exec = self._botao(botoes, "Executar", executar, destaque=True)
        b_canc.pack(side="right", padx=4); b_exec.pack(side="right", padx=4)
        if d.get("acao") == "executar": b_edit.pack(side="right", padx=4)
        self.janelas.append(quadro)
        with self._editar():
            self._nova_linha()
            self.chat.window_create("end-1c", window=quadro, padx=4, pady=4)
            self.chat.insert("end", "\n\n")
        self.chat.see("end")

    def _iniciar_execucao(self, d):
        if d.get("acao") == "executar" and ferramentas.comando_perigoso(
            d.get("comando", "")
        ):
            if not messagebox.askyesno("Confirmação dupla",
                f"Comando PERIGOSO:\n\n{d.get('comando')}\n\nTem certeza?",
                icon="warning", parent=self.root):
                self.escrever("[Recusado por segurança]\n\n", "dica")
                self.atual["mensagens"].append({"role": "tool",
                    "content": "[RESULTADO DA FERRAMENTA]\nusuário recusou comando perigoso."})
                self.agente_passo_concluido(continuar=False); return
        senha = None
        usa_sudo = bool(d.get("sudo")) or (
            d.get("acao") == "executar" and isinstance(d.get("comando"), str)
            and ferramentas.comando_usa_sudo(d["comando"]))
        if usa_sudo:
            senha = simpledialog.askstring("Senha do sudo",
                "O assistente precisa da sua senha para:\n\n"
                + (d.get("motivo") or ferramentas.resumo_acao(d))
                + "\n\nA senha não é guardada.", show="*", parent=self.root)
            if senha is None:
                self.escrever("[Cancelado: senha não informada]\n\n", "dica")
                self.atual["mensagens"].append({"role": "tool",
                    "content": "[RESULTADO DA FERRAMENTA]\nusuário não informou a senha."})
                self.agente_passo_concluido(continuar=False); return
            senha = senha.strip()
        if d.get("acao") in {"bloquear", "suspender"}:
            if not messagebox.askyesno(
                "Confirmar ação crítica",
                f"Confirma {d['acao']} o computador agora?",
                icon="warning", parent=self.root,
            ):
                self.escrever("[Ação crítica cancelada]\n\n", "dica")
                self.atual["mensagens"].append({
                    "role": "tool",
                    "content": "[RESULTADO DA FERRAMENTA]\nação cancelada pelo usuário.",
                })
                self.agente_passo_concluido(continuar=False)
                return
        threading.Thread(target=self._rodar_acao, args=(d, senha), daemon=True).start()

    def _rodar_acao(self, d, senha):
        log_agente("AÇÃO " + json.dumps(d, ensure_ascii=False))
        if d.get("acao") == "ver_tela":
            r = _exec_ver_tela(self.cfg)
        else:
            r = ferramentas.executar_acao(d, senha, self.cfg)
        log_agente(f"RESULTADO ok={r.get('ok')} erro={(r.get('erro') or '')[:200]!r}")
        self.fila.put(("acao_resultado", r))

    def _render_resultado(self, r):
        ok = bool(r.get("ok")); saida = r.get("saida") or ""; erro = r.get("erro") or ""
        imagem = r.get("imagem")

        def compactar(texto):
            if len(texto) <= MAX_SAIDA_INTERFACE:
                return texto
            total = len(texto)
            return (
                texto[:MAX_SAIDA_INTERFACE].rstrip()
                + f"\n[saída resumida na interface; {total} caracteres no total]"
            )

        blocos = ["[RESULTADO DA FERRAMENTA]", "ok: sim" if ok else "ok: não"]
        if saida: blocos.append("saída:\n" + saida)
        if erro: blocos.append("erro:\n" + erro)
        if imagem: blocos.append("[imagem anexada: " + imagem.get("nome", "imagem") + "]")
        if ok:
            saida_visivel = compactar(saida)
            if saida_visivel: self.escrever(saida_visivel + "\n", "ia")
            if imagem: self.escrever("Imagem enviada ao modelo\n", "ia")
        else:
            if erro: self.escrever(compactar(erro) + "\n", "erro")
            saida_visivel = compactar(saida)
            if saida_visivel: self.escrever(saida_visivel + "\n", "ia")
        self.escrever("\n", "ia")
        entrada = {"role": "tool", "content": "\n".join(blocos)}
        if imagem: entrada["imagem"] = imagem
        self.atual["mensagens"].append(entrada)
        if self.atual["id"]: self.chats.salvar(self.atual)
        else: self.chats.salvar_sessao(self.atual["mensagens"])

    def agente_passo_concluido(self, continuar):
        if not continuar or not self.cfg["agente_ativo"]:
            self.ocupado = False; self._terminar(""); return
        if self.agente_passos >= int(self.cfg.get("agente_max_passos", 5)):
            self.nota(f"Limite de {self.cfg.get('agente_max_passos', 5)} passos atingido.")
            self.ocupado = False; self._terminar(""); return
        self.agente_passos += 1
        self.continuar_apos_ferramenta()

    def continuar_apos_ferramenta(self):
        self.ocupado = True; self.resposta = ""; self._mostrado = 0
        self.fonte_resposta = None
        self.fonte_resposta = None
        self.n_trechos = self.n_raciocinio = 0
        self.t_inicio = time.time(); self.t_primeira = 0.0
        with self._editar():
            self.chat.insert("end", "Assistente\n", "rotulo")
            self.chat.mark_set("inicio_resp", "end-1c")
            self.chat.mark_gravity("inicio_resp", "left")
        self.chat.see("end")
        mensagens = ([{"role": "system", "content": self.montar_sistema()}]
                     + self.mensagens_api())
        threading.Thread(target=self.pedir,
                         args=(mensagens, dict(self.cfg["extra"]),
                               self._config_api_snapshot()),
                         daemon=True).start()

    def mensagens_api(self):
        saida = []
        for m in limitar_historico(self.atual["mensagens"]):
            if m["role"] == "tool":
                img = m.get("imagem")
                if img:
                    saida.append({"role": "user", "content": [
                        {"type": "text", "text": m["content"]},
                        {"type": "image_url",
                         "image_url": {"url": f"data:{img['mime']};base64,{img['b64']}"}},
                    ]})
                else:
                    saida.append({"role": "user", "content": m["content"]})
                continue
            conteudo = m.get("content", "")
            anexos = m.get("anexos") or []
            if not anexos:
                saida.append({"role": m["role"], "content": conteudo}); continue
            partes = []; texto_extra = []
            for a in anexos:
                if a["tipo"] == "texto":
                    texto_extra.append(
                        f"\n\n--- arquivo: {a['nome']} ---\n```\n{a['conteudo']}\n```")
                elif a["tipo"] == "binario":
                    texto_extra.append(
                        f"\n\n[arquivo binário: {a['nome']} ({a['tamanho']} bytes)]")
                elif a["tipo"] == "imagem":
                    partes.append({"type": "image_url",
                        "image_url": {"url": f"data:{a['mime']};base64,{a['b64']}"}})
            partes.insert(0, {"type": "text", "text": conteudo + "".join(texto_extra)})
            saida.append({"role": m["role"], "content": partes})
        return saida

    def _atualizar_topo(self):
        self.lbl_titulo.config(text=self.atual["titulo"])
        if self.atual["id"] is None:
            self.btn_salvar.pack(side="right", padx=(0, 8), after=self.btn_pers)
        else: self.btn_salvar.pack_forget()

    def render_historico(self):
        self._limpar_chat()
        with self._editar():
            for m in self.atual["mensagens"]:
                anexos = m.get("anexos") or []
                sufixo = ""
                if anexos:
                    sufixo = "  [anexos: " + ", ".join(a["nome"] for a in anexos) + "]"
                if m["role"] == "user":
                    self.chat.insert("end", "Você\n", "rotulo")
                    self.chat.insert("end", m["content"] + sufixo + "\n\n", "voce")
                elif m["role"] == "tool":
                    corpo = m["content"].replace("[RESULTADO DA FERRAMENTA]\n", "")
                    if len(corpo) > MAX_SAIDA_INTERFACE:
                        corpo = (
                            corpo[:MAX_SAIDA_INTERFACE].rstrip()
                            + "\n[saída resumida na interface]"
                        )
                    self.chat.insert("end", "Ferramenta\n", "rotulo")
                    self.chat.insert("end", corpo + "\n\n", "ferramenta")
                else:
                    self.chat.insert("end", "Assistente\n", "rotulo")
                    self._render_md(m["content"]); self._nova_linha()
                    self.chat.insert("end", "\n")
            if not self.atual["mensagens"]:
                if not self._tem_chave_remota() and self.cfg["provider"] != "ollama":
                    self.chat.insert("end",
                        "Falta a chave da API. Abra Personalidade e memória.\n\n", "erro")
                self.chat.insert("end",
                    "Pergunte qualquer coisa. /ajuda mostra os comandos.\n\n", "dica")
        self.chat.see("end"); self._atualizar_topo()

    def atualizar_lista(self):
        termo = self.var_busca.get() if hasattr(self, "var_busca") else ""
        self.itens_lista = []; nomes = []
        if not termo.strip():
            self.itens_lista.append(None); nomes.append(TITULO_SESSAO)
        for c in self.chats.buscar(termo):
            self.itens_lista.append(c["id"]); nomes.append(c["titulo"])
        self._silencio_lista = True
        self.lista.delete(0, "end")
        for n in nomes: self.lista.insert("end", n)
        if self.atual["id"] in self.itens_lista:
            i = self.itens_lista.index(self.atual["id"])
            self.lista.selection_set(i); self.lista.see(i)
        self._silencio_lista = False

    def _ao_selecionar(self, _e=None):
        if self._silencio_lista: return
        sel = self.lista.curselection()
        if not sel: return
        id_ = self.itens_lista[sel[0]]
        if self.ocupado: self.atualizar_lista(); return
        self.abrir_conversa(id_)
    def _menu_contexto(self, e):
        i = self.lista.nearest(e.y)
        if 0 <= i < len(self.itens_lista):
            self.lista.selection_clear(0, "end"); self.lista.selection_set(i)
            self._ao_selecionar(); self.menu.tk_popup(e.x_root, e.y_root)
    def abrir_conversa(self, id_):
        if self.ocupado: return
        self.atual = self.sessao if id_ is None else self.chats.cache[id_]
        self.render_historico(); self.atualizar_lista(); self.entrada.focus_set()
    def novo_chat(self):
        if self.ocupado: return
        self.atual = self.chats.criar(TITULO_NOVO)
        self.var_busca.set(""); self.render_historico()
        self.atualizar_lista(); self.entrada.focus_set()

    def salvar_sessao(self, nome=None):
        if self.ocupado: return
        if self.atual["id"] is not None or not self.sessao["mensagens"]:
            self.nota("Não há nada para salvar ainda."); return
        primeiro = next((m for m in self.sessao["mensagens"] if m["role"] == "user"), None)
        nome = (nome if isinstance(nome, str) and nome
                else self._titulo_de(primeiro["content"] if primeiro else "Novo chat"))
        c = self.chats.criar(nome, self.sessao["mensagens"])
        self.sessao["mensagens"] = []
        self.chats.salvar_sessao([])
        self.atual = c
        self.render_historico(); self.atualizar_lista(); self.entrada.focus_set()

    @staticmethod
    def _titulo_de(texto):
        t = " ".join(texto.split())
        return t[:40] + ("..." if len(t) > 40 else "") or TITULO_NOVO

    def renomear_chat(self):
        if self.atual["id"] is None:
            self.nota("A sessão atual não tem nome."); return
        novo = simpledialog.askstring("Renomear chat", "Novo nome:",
                                      initialvalue=self.atual["titulo"], parent=self.root)
        if novo and novo.strip():
            self.atual["titulo"] = novo.strip(); self.chats.salvar(self.atual)
            self.atualizar_lista(); self._atualizar_topo()

    def excluir_chat(self):
        if self.ocupado: return
        if self.atual["id"] is None: self.limpar(); return
        if messagebox.askyesno("Excluir chat",
                               f"Excluir este chat para sempre?",
                               parent=self.root):
            self.chats.excluir(self.atual["id"]); self.atual = self.sessao
            self.render_historico(); self.atualizar_lista()

    def limpar(self):
        if self.ocupado: return
        if self.atual["id"] and self.atual["mensagens"]:
            if not messagebox.askyesno("Limpar chat",
                "Apagar todas as mensagens deste chat salvo?", parent=self.root): return
        self.atual["mensagens"].clear()
        if self.atual["id"]: self.chats.salvar(self.atual)
        else: self.chats.salvar_sessao([])
        self.render_historico()

    def comando(self, texto):
        partes = texto.split(None, 1)
        cmd = partes[0].lower(); arg = partes[1].strip() if len(partes) > 1 else ""
        if cmd == "/ajuda": self.nota(AJUDA)
        elif cmd == "/lembrar":
            if arg: self.memoria.adicionar(arg); self.nota(f"Anotado: {arg}")
            else: self.nota("Uso: /lembrar <texto>")
        elif cmd == "/memoria":
            if self.memoria.itens:
                self.nota("\n".join(f"{i}. {x['texto']}"
                                    for i, x in enumerate(self.memoria.itens, 1)))
            else: self.nota("Memória vazia.")
        elif cmd == "/esquecer":
            if arg.isdigit() and 1 <= int(arg) <= len(self.memoria.itens):
                self.nota(f"Esquecido: {self.memoria.remover(int(arg))['texto']}")
            else: self.nota("Uso: /esquecer <número>")
        elif cmd == "/personalidade": self.abrir_config()
        elif cmd in ("/provedor", "/provider"):
            if arg:
                if arg in PROVIDERS:
                    self.cfg["provider"] = arg
                    salvar_config(provider=arg)
                    self.nota(f"Provedor: {PROVIDERS[arg]['nome']}. "
                              f"Modelo: {self.obter_modelo()}")
                    self._atualizar_status_topo()
                else:
                    self.nota("Provedores: " + ", ".join(PROVIDERS.keys()))
            else:
                lista = "\n".join(
                    f"  {'*' if k == self.cfg['provider'] else ' '} {k}  -- {v['nome']}"
                    for k, v in PROVIDERS.items())
                self.nota(f"Provedor ativo: {self.cfg['provider']}\n\n{lista}")
        elif cmd == "/modelo":
            if arg:
                self.cfg["modelos"][self.cfg["provider"]] = arg
                for perfil in ("rapido", "pesado"):
                    self.cfg["modelos_perfil"].setdefault(perfil, {})[
                        self.cfg["provider"]
                    ] = arg
                salvar_config(modelos=self.cfg["modelos"],
                              modelos_perfil=self.cfg["modelos_perfil"])
                self.nota(f"Modelo ({self.cfg['provider']}): {arg}")
                self._atualizar_status_topo()
            else:
                self.nota(f"Provedor: {self.cfg['provider']} · Modelo: {self.obter_modelo()}")
        elif cmd == "/perfil":
            if arg:
                perfil = arg.lower()
                if perfil not in api_router.PERFIS:
                    self.nota("Uso: /perfil auto|rapido|pesado")
                else:
                    self.cfg["perfil"] = perfil
                    salvar_config(perfil=perfil)
                    self._atualizar_status_topo()
                    self.nota(f"Perfil de velocidade: {perfil}")
            else:
                self.nota(f"Perfil de velocidade: {self.cfg.get('perfil', 'auto')}")
        elif cmd == "/agente":
            self.cfg["agente_ativo"] = not self.cfg["agente_ativo"]
            salvar_config(agente_ativo=self.cfg["agente_ativo"])
            self._atualizar_status_topo()
            self.nota("Modo agente " + ("ativado" if self.cfg["agente_ativo"] else "desativado"))
        elif cmd == "/fixo":
            self.cfg["fixo"] = not self.cfg.get("fixo", True)
            salvar_config(fixo=self.cfg["fixo"])
            self.root.attributes("-topmost", self.cfg["fixo"])
            self.nota("Janela fixa " + ("ativada" if self.cfg["fixo"] else "desativada"))
        elif cmd == "/ver": self.ver_tela_agora()
        elif cmd == "/tempo_real":
            if arg.isdigit():
                n = max(0, min(300, int(arg)))
                self.cfg["tempo_real_segundos"] = n
                salvar_config(tempo_real_segundos=n)
                self.nota(f"Captura contínua: {n}s" if n else "Captura contínua desligada")
            else:
                at = self.cfg.get("tempo_real_segundos", 0)
                self.nota(f"Captura contínua: {at}s")
        elif cmd == "/falar":
            self.cfg["auto_falar"] = not self.cfg.get("auto_falar", False)
            salvar_config(auto_falar=self.cfg["auto_falar"])
            self.nota("Auto-falar " + ("ligado" if self.cfg["auto_falar"] else "desligado"))
        elif cmd == "/escutar": self.escutar_voz()
        elif cmd == "/salvar": self.salvar_sessao(arg or None)
        elif cmd == "/limpar": self.limpar()
        else: self.nota("Comando desconhecido. Digite /ajuda.")

    def montar_sistema(self):
        partes = [PROMPT_BASE]
        pers = ler_personalidade().strip()
        if pers: partes.append("Personalidade desejada pelo usuário:\n" + pers)
        if self.memoria.itens:
            partes.append("O usuário pediu para você lembrar:\n"
                          + "\n".join("- " + i["texto"] for i in self.memoria.itens[-40:]))
        if self.cfg["aprender"] and self.cfg["categorias"]:
            cats = "; ".join(CATEGORIAS[c] for c in self.cfg["categorias"])
            partes.append(INSTRUCAO_APRENDER.format(cats=cats))
        if self.cfg["agente_ativo"]: partes.append(INSTRUCAO_AGENTE)
        return "\n\n".join(partes)

    def abrir_config(self):
        if self.janela_cfg is not None and self.janela_cfg.winfo_exists():
            self.janela_cfg.lift(); return
        w = tk.Toplevel(self.root); self.janela_cfg = w
        w.title("Configurações"); w.configure(bg=FUNDO)
        w.transient(self.root)
        w.geometry("720x820"); w.minsize(560, 500)
        w.resizable(True, True)
        canvas = tk.Canvas(w, bg=FUNDO, highlightthickness=0)
        scroll = tk.Scrollbar(w, orient="vertical", command=canvas.yview)
        frame = tk.Frame(canvas, bg=FUNDO)
        canvas.create_window((0, 0), window=frame, anchor="nw")
        canvas.configure(yscrollcommand=scroll.set)
        canvas.pack(side="left", fill="both", expand=True)
        scroll.pack(side="right", fill="y")

        def _wheel(e):
            if getattr(e, "num", 0) == 4 or getattr(e, "delta", 0) > 0:
                canvas.yview_scroll(-3, "units")
            elif getattr(e, "num", 0) == 5 or getattr(e, "delta", 0) < 0:
                canvas.yview_scroll(3, "units")
            return "break"
        def _bind_wheel(widget):
            widget.bind("<MouseWheel>", _wheel)
            widget.bind("<Button-4>", _wheel)
            widget.bind("<Button-5>", _wheel)
            for c in widget.winfo_children():
                _bind_wheel(c)
        def _on_frame_config(_e=None):
            canvas.configure(scrollregion=canvas.bbox("all"))
            _bind_wheel(frame)
        frame.bind("<Configure>", _on_frame_config)
        canvas.bind("<MouseWheel>", _wheel)
        canvas.bind("<Button-4>", _wheel)
        canvas.bind("<Button-5>", _wheel)

        def titulo(t):
            tk.Label(frame, text=t, bg=FUNDO, fg=DESTAQUE,
                     font=("DejaVu Sans", 11, "bold"), anchor="w"
                     ).pack(fill="x", padx=16, pady=(14, 2))
        def explica(t):
            tk.Label(frame, text=t, bg=FUNDO, fg=CINZA, font=("DejaVu Sans", 9),
                     anchor="w", justify="left", wraplength=580
                     ).pack(fill="x", padx=16)

        titulo("Provedor de IA")
        explica("Cada usuário cola a própria chave. A chave é detectada pelo prefixo. "
                "Fica em ~/.config/assistente/config.json (permissão 600).")
        linha_p = tk.Frame(frame, bg=FUNDO); linha_p.pack(fill="x", padx=16, pady=(6, 2))
        tk.Label(linha_p, text="Provedor:", bg=FUNDO, fg=TEXTO,
                 font=("DejaVu Sans", 10)).pack(side="left")
        var_prov = tk.StringVar(value=self.cfg["provider"])
        opt = tk.OptionMenu(linha_p, var_prov, *PROVIDERS.keys())
        opt.config(bg=FUNDO_CAIXA, fg=TEXTO, activebackground=BORDA,
                   highlightthickness=0, bd=0, font=("DejaVu Sans", 10))
        opt["menu"].config(bg=FUNDO_CAIXA, fg=TEXTO)
        opt.pack(side="left", padx=6)

        lbl_info = tk.Label(frame, text="", bg=FUNDO, fg=CINZA, justify="left",
                            anchor="w", wraplength=580, font=("DejaVu Sans", 9))
        lbl_info.pack(fill="x", padx=16, pady=(2, 4))

        linha_k = tk.Frame(frame, bg=FUNDO); linha_k.pack(fill="x", padx=16, pady=(2, 2))
        tk.Label(linha_k, text="Chave:", bg=FUNDO, fg=TEXTO,
                 font=("DejaVu Sans", 10)).pack(side="left")
        var_chave = tk.StringVar()
        ent_chave = tk.Entry(linha_k, textvariable=var_chave, show="*", width=42,
                             bg=FUNDO_CAIXA, fg=TEXTO, bd=0, insertbackground=TEXTO,
                             highlightthickness=1, highlightbackground=BORDA,
                             highlightcolor=DESTAQUE, font=("DejaVu Sans", 10))
        ent_chave.pack(side="left", padx=6, ipady=3)
        aviso_ch = tk.Label(frame, text="", bg=FUNDO, fg=VERDE,
                            font=("DejaVu Sans", 9), anchor="w")
        aviso_ch.pack(fill="x", padx=16)

        linha_b = tk.Frame(frame, bg=FUNDO); linha_b.pack(fill="x", padx=16, pady=(4, 8))
        btn_salvar_ch = self._botao(linha_b, "Salvar chave e modelos", None, destaque=True)
        btn_salvar_ch.pack(side="left")
        btn_link = self._botao(linha_b, "Como obter a chave", None)
        btn_link.pack(side="left", padx=6)

        titulo("Perfil de velocidade e fallback")
        explica("No perfil automático, pedidos diretos usam modelos rápidos; visão, "
                "código e análises longas usam modelos mais capazes.")
        linha_perfil = tk.Frame(frame, bg=FUNDO)
        linha_perfil.pack(fill="x", padx=16, pady=(6, 2))
        tk.Label(linha_perfil, text="Perfil:", bg=FUNDO, fg=TEXTO,
                 font=("DejaVu Sans", 10)).pack(side="left")
        var_perfil = tk.StringVar(value=self.cfg.get("perfil", "auto"))
        menu_perfil = tk.OptionMenu(linha_perfil, var_perfil, "auto", "rapido", "pesado")
        menu_perfil.config(bg=FUNDO_CAIXA, fg=TEXTO, activebackground=BORDA,
                           highlightthickness=0, bd=0)
        menu_perfil["menu"].config(bg=FUNDO_CAIXA, fg=TEXTO)
        menu_perfil.pack(side="left", padx=6)
        vars_modelo_perfil = {}
        for perfil, rotulo in (("rapido", "Modelo rápido:"), ("pesado", "Modelo pesado:")):
            linha = tk.Frame(frame, bg=FUNDO)
            linha.pack(fill="x", padx=16, pady=(3, 2))
            tk.Label(linha, text=rotulo, bg=FUNDO, fg=TEXTO,
                     font=("DejaVu Sans", 10), width=17, anchor="w").pack(side="left")
            variavel = tk.StringVar()
            vars_modelo_perfil[perfil] = variavel
            tk.Entry(
                linha, textvariable=variavel, bg=FUNDO_CAIXA, fg=TEXTO,
                bd=0, insertbackground=TEXTO, highlightthickness=1,
                highlightbackground=BORDA, highlightcolor=DESTAQUE,
                font=("DejaVu Sans", 10),
            ).pack(side="left", fill="x", expand=True, ipady=3)

        linha_fallback = tk.Frame(frame, bg=FUNDO)
        linha_fallback.pack(fill="x", padx=16, pady=(6, 2))
        var_fallback = tk.BooleanVar(value=self.cfg["roteador"]["ativo"])
        tk.Checkbutton(
            linha_fallback, text="Tentar outros provedores automaticamente",
            variable=var_fallback, bg=FUNDO, fg=TEXTO, selectcolor=FUNDO_CAIXA,
            activebackground=FUNDO, activeforeground=TEXTO,
            highlightthickness=0, bd=0,
        ).pack(side="left")
        tk.Label(frame, text="Prioridade após o provedor principal (separe por vírgula):",
                 bg=FUNDO, fg=CINZA, font=("DejaVu Sans", 9), anchor="w"
                 ).pack(fill="x", padx=16, pady=(4, 1))
        var_prioridade = tk.StringVar(value=", ".join(
            self.cfg["roteador"]["prioridade"] or [
                nome for nome in api_router.ORDEM_PADRAO
                if nome != self.cfg["provider"]
            ]
        ))
        tk.Entry(
            frame, textvariable=var_prioridade, bg=FUNDO_CAIXA, fg=TEXTO,
            bd=0, insertbackground=TEXTO, highlightthickness=1,
            highlightbackground=BORDA, highlightcolor=DESTAQUE,
            font=("DejaVu Sans", 10),
        ).pack(fill="x", padx=16, pady=(0, 8), ipady=3)

        def atualizar_secao_prov(*_):
            p = var_prov.get()
            if p not in PROVIDERS: return
            info = PROVIDERS[p]
            lbl_info.config(
                text=f"{info['nome']}\nEndpoint: {info['base_url']}\n"
                     f"Formato: {info['formato']} · "
                     f"Visão: {'sim' if info['visao'] else 'não'}\n"
                     f"Como obter: {info['como_obter']}")
            var_chave.set(self.cfg["chaves"].get(p, ""))
            for perfil in ("rapido", "pesado"):
                modelos = self.cfg["modelos_perfil"].get(perfil, {})
                vars_modelo_perfil[perfil].set(
                    modelos.get(p)
                    or (self.cfg["modelos"].get(p) if perfil == "rapido" else "")
                    or info["modelos_perfil"][perfil]
                )
            aviso_ch.config(text="")
        var_prov.trace_add("write", atualizar_secao_prov)
        atualizar_secao_prov()

        def salvar_ch():
            p = var_prov.get()
            prioridade = []
            for nome in var_prioridade.get().split(","):
                nome = nome.strip().lower()
                if not nome:
                    continue
                if nome not in PROVIDERS:
                    messagebox.showerror(
                        "Prioridade inválida", f"Provedor desconhecido: {nome}",
                        parent=w,
                    )
                    return
                if nome != p and nome not in prioridade:
                    prioridade.append(nome)
            self.cfg["provider"] = p
            self.cfg["chaves"][p] = var_chave.get().strip()
            self.cfg["perfil"] = var_perfil.get()
            for perfil in ("rapido", "pesado"):
                modelo = vars_modelo_perfil[perfil].get().strip()
                self.cfg["modelos_perfil"][perfil][p] = (
                    modelo or PROVIDERS[p]["modelos_perfil"][perfil]
                )
            self.cfg["modelos"][p] = self.cfg["modelos_perfil"]["rapido"][p]
            self.cfg["roteador"] = {
                "ativo": var_fallback.get(),
                "prioridade": prioridade,
            }
            salvar_config(provider=p, chaves=self.cfg["chaves"],
                          modelos=self.cfg["modelos"],
                          modelos_perfil=self.cfg["modelos_perfil"],
                          perfil=self.cfg["perfil"], roteador=self.cfg["roteador"])
            aviso_ch.config(text="Chave salva")
            aviso_ch.config(text="Chave e modelos salvos")
            self._atualizar_status_topo()
            threading.Thread(target=self.roteador_api.aquecer, args=(self.obter_url(),),
                             daemon=True).start()
        def abrir_link():
            webbrowser.open(PROVIDERS[var_prov.get()]["como_obter"])
        btn_salvar_ch.config(command=salvar_ch)
        btn_link.config(command=abrir_link)

        titulo("Personalidade")
        explica("Como o assistente deve se comportar. Vale para todas as conversas.")
        caixa = tk.Text(frame, height=4, wrap="word", bg=FUNDO_CAIXA, fg=TEXTO, bd=0,
                        insertbackground=TEXTO, font=("DejaVu Sans", 10), padx=8, pady=8,
                        highlightthickness=1, highlightbackground=BORDA,
                        highlightcolor=DESTAQUE)
        caixa.pack(fill="x", padx=16, pady=6)
        caixa.insert("1.0", ler_personalidade().strip())
        linha = tk.Frame(frame, bg=FUNDO); linha.pack(fill="x", padx=16)
        aviso_pers = tk.Label(linha, text="", bg=FUNDO, fg=VERDE, font=("DejaVu Sans", 9))
        def salvar_pers():
            salvar_personalidade(caixa.get("1.0", "end"))
            aviso_pers.config(text="Salvo")
        def padrao():
            caixa.delete("1.0", "end"); caixa.insert("1.0", PERSONALIDADE_PADRAO)
        self._botao(linha, "Salvar", salvar_pers, destaque=True).pack(side="left")
        self._botao(linha, "Restaurar padrão", padrao).pack(side="left", padx=8)
        aviso_pers.pack(side="left", padx=8)

        titulo("Janela")
        var_fixo = tk.BooleanVar(value=self.cfg.get("fixo", True))
        def aplicar_fixo():
            self.cfg["fixo"] = var_fixo.get()
            salvar_config(fixo=self.cfg["fixo"])
            self.root.attributes("-topmost", self.cfg["fixo"])
        tk.Checkbutton(frame, text="Manter janela sempre no topo (fixa)",
                       variable=var_fixo, command=aplicar_fixo,
                       bg=FUNDO, fg=TEXTO, selectcolor=FUNDO_CAIXA,
                       activebackground=FUNDO, activeforeground=TEXTO,
                       anchor="w", highlightthickness=0, bd=0,
                       font=("DejaVu Sans", 10)).pack(fill="x", padx=16, pady=(6, 2))

        titulo("Tempo real")
        var_tr = tk.StringVar(value=str(self.cfg.get("tempo_real_segundos", 0)))
        def aplicar_tr():
            try: n = max(0, min(300, int(var_tr.get())))
            except ValueError: n = 0
            self.cfg["tempo_real_segundos"] = n
            var_tr.set(str(n))
            salvar_config(tempo_real_segundos=n)
        linha_tr = tk.Frame(frame, bg=FUNDO); linha_tr.pack(fill="x", padx=16, pady=(6, 2))
        tk.Label(linha_tr, text="Capturar a cada", bg=FUNDO, fg=TEXTO,
                 font=("DejaVu Sans", 10)).pack(side="left")
        ent_tr = tk.Entry(linha_tr, textvariable=var_tr, width=4, bg=FUNDO_CAIXA,
                          fg=TEXTO, bd=0, insertbackground=TEXTO, highlightthickness=1,
                          highlightbackground=BORDA)
        ent_tr.pack(side="left", padx=4, ipady=2)
        tk.Label(linha_tr, text="segundos (0 = desligado)", bg=FUNDO, fg=CINZA,
                 font=("DejaVu Sans", 9)).pack(side="left")
        ent_tr.bind("<FocusOut>", lambda e: aplicar_tr())
        ent_tr.bind("<Return>", lambda e: aplicar_tr())

        titulo("Voz")
        if not TEM_STT and not TEM_TTS:
            explica("Nem STT nem TTS instalados.\n"
                    "sudo apt install espeak-ng portaudio19-dev python3-pyaudio\n"
                    "pip3 install --user --break-system-packages SpeechRecognition pyttsx3")
        else:
            var_auto = tk.BooleanVar(value=self.cfg.get("auto_falar", False))
            def aplicar_auto():
                self.cfg["auto_falar"] = var_auto.get()
                salvar_config(auto_falar=self.cfg["auto_falar"])
            tk.Checkbutton(frame, text="Falar a resposta automaticamente",
                           variable=var_auto, command=aplicar_auto,
                           bg=FUNDO, fg=TEXTO, selectcolor=FUNDO_CAIXA,
                           activebackground=FUNDO, activeforeground=TEXTO,
                           anchor="w", highlightthickness=0, bd=0,
                           font=("DejaVu Sans", 10)).pack(fill="x", padx=16, pady=(6, 2))
            linha_id = tk.Frame(frame, bg=FUNDO); linha_id.pack(fill="x", padx=16, pady=(2, 2))
            tk.Label(linha_id, text="Idioma STT:", bg=FUNDO, fg=TEXTO,
                     font=("DejaVu Sans", 10)).pack(side="left")
            var_idioma = tk.StringVar(value=self.cfg.get("stt_idioma", "pt-BR"))
            def aplicar_idioma():
                self.cfg["stt_idioma"] = var_idioma.get() or "pt-BR"
                salvar_config(stt_idioma=self.cfg["stt_idioma"])
            opt2 = tk.OptionMenu(linha_id, var_idioma, "pt-BR", "pt-PT", "en-US", "es-ES")
            opt2.config(bg=FUNDO_CAIXA, fg=TEXTO, activebackground=BORDA,
                        highlightthickness=0, bd=0)
            opt2["menu"].config(bg=FUNDO_CAIXA, fg=TEXTO)
            opt2.pack(side="left", padx=4)
            var_idioma.trace_add("write", lambda *a: aplicar_idioma())

        titulo("Modo agente")
        var_ag = tk.BooleanVar(value=self.cfg["agente_ativo"])
        var_max = tk.StringVar(value=str(self.cfg["agente_max_passos"]))
        def aplicar_ag():
            self.cfg["agente_ativo"] = var_ag.get()
            try: self.cfg["agente_max_passos"] = max(1, min(20, int(var_max.get())))
            except ValueError: self.cfg["agente_max_passos"] = 5
            var_max.set(str(self.cfg["agente_max_passos"]))
            salvar_config(agente_ativo=self.cfg["agente_ativo"],
                          agente_max_passos=self.cfg["agente_max_passos"])
        linha_ag = tk.Frame(frame, bg=FUNDO); linha_ag.pack(fill="x", padx=16, pady=(6, 2))
        tk.Checkbutton(linha_ag, text="Ativar modo agente", variable=var_ag,
            command=aplicar_ag, bg=FUNDO, fg=TEXTO, selectcolor=FUNDO_CAIXA,
            activebackground=FUNDO, activeforeground=TEXTO, anchor="w",
            highlightthickness=0).pack(side="left")
        tk.Label(linha_ag, text="  passos/mensagem:", bg=FUNDO, fg=CINZA,
                 font=("DejaVu Sans", 9)).pack(side="left")
        entrada_max = tk.Entry(linha_ag, textvariable=var_max, width=3, bg=FUNDO_CAIXA,
            fg=TEXTO, bd=0, insertbackground=TEXTO, highlightthickness=1,
            highlightbackground=BORDA)
        entrada_max.pack(side="left", padx=4, ipady=2)
        entrada_max.bind("<FocusOut>", lambda e: aplicar_ag())
        entrada_max.bind("<Return>", lambda e: aplicar_ag())

        titulo("Aprendizado")
        var_ativo = tk.BooleanVar(value=self.cfg["aprender"])
        vars_cat = {c: tk.BooleanVar(value=c in self.cfg["categorias"]) for c in CATEGORIAS}
        def aplicar():
            self.cfg["aprender"] = var_ativo.get()
            self.cfg["categorias"] = [c for c, v in vars_cat.items() if v.get()]
            salvar_config(aprender=self.cfg["aprender"], categorias=self.cfg["categorias"])
            for cb in cbs: cb.config(state="normal" if var_ativo.get() else "disabled")
        def check(pai, texto, var):
            return tk.Checkbutton(pai, text=texto, variable=var, command=aplicar,
                bg=FUNDO, fg=TEXTO, selectcolor=FUNDO_CAIXA, activebackground=FUNDO,
                activeforeground=TEXTO, disabledforeground=CINZA, anchor="w",
                highlightthickness=0, bd=0, font=("DejaVu Sans", 10))
        check(frame, "Permitir sugestões", var_ativo).pack(fill="x", padx=16, pady=(6, 0))
        cbs = []
        for c, nome in CATEGORIAS.items():
            cb = check(frame, nome, vars_cat[c]); cb.pack(fill="x", padx=40); cbs.append(cb)
        estado = "normal" if var_ativo.get() else "disabled"
        for cb in cbs: cb.config(state=estado)

        titulo("Memória")
        quadro = tk.Frame(frame, bg=FUNDO)
        quadro.pack(fill="both", expand=True, padx=16, pady=6)
        lista = tk.Listbox(quadro, bg=FUNDO_CAIXA, fg=TEXTO, bd=0, height=5,
                           highlightthickness=1, highlightbackground=BORDA,
                           selectbackground=BORDA, selectforeground=TEXTO,
                           activestyle="none", exportselection=False,
                           font=("DejaVu Sans", 10))
        lista.pack(fill="both", expand=True)
        def recarregar():
            lista.delete(0, "end")
            for x in self.memoria.itens: lista.insert("end", x["texto"])
        def apagar():
            sel = lista.curselection()
            if sel: self.memoria.remover(sel[0] + 1); recarregar()
        def adicionar():
            t = novo.get().strip()
            if t: self.memoria.adicionar(t); novo.delete(0, "end"); recarregar()
        linha2 = tk.Frame(frame, bg=FUNDO); linha2.pack(fill="x", padx=16, pady=(0, 14))
        novo = tk.Entry(linha2, bg=FUNDO_CAIXA, fg=TEXTO, bd=0, insertbackground=TEXTO,
                        highlightthickness=1, highlightbackground=BORDA,
                        highlightcolor=DESTAQUE, font=("DejaVu Sans", 10))
        novo.pack(side="left", fill="x", expand=True, ipady=4)
        novo.bind("<Return>", lambda e: adicionar())
        self._botao(linha2, "Adicionar", adicionar, destaque=True).pack(side="left", padx=6)
        self._botao(linha2, "Excluir selecionada", apagar).pack(side="left")
        recarregar()

    def enviar(self, _evento=None):
        if self.ocupado: return "break"
        texto = self.entrada.get("1.0", "end").strip()
        if not texto and not self.anexos: return "break"
        self.entrada.delete("1.0", "end")
        if texto.startswith("/"):
            self.comando(texto); return "break"
        if not self.atual["mensagens"]:
            self._limpar_chat()
            if self.atual["id"] and self.atual["titulo"] == TITULO_NOVO:
                self.atual["titulo"] = self._titulo_de(texto or "Anexos")
                self.chats.salvar(self.atual); self.atualizar_lista(); self._atualizar_topo()
        msg = {"role": "user", "content": texto or "(sem texto)"}
        if self.anexos:
            msg["anexos"] = list(self.anexos)
            self.anexos.clear(); self._atualizar_anexos()
        with self._editar():
            self.chat.insert("end", "Você\n", "rotulo")
            sufixo = "  [anexos: " + ", ".join(a["nome"] for a in msg.get("anexos") or []) + "]" if msg.get("anexos") else ""
            self.chat.insert("end", (texto or "(sem texto)") + sufixo + "\n\n", "voce")
            self.chat.insert("end", "Assistente\n", "rotulo")
            self.chat.mark_set("inicio_resp", "end-1c")
            self.chat.mark_gravity("inicio_resp", "left")
        self.chat.see("end")
        self.atual["mensagens"].append(msg)
        if self.atual["id"] is None:
            self.chats.salvar_sessao(self.atual["mensagens"])
        self.ocupado = True; self.resposta = ""; self._mostrado = 0
        self.agente_passos = 0; self.n_trechos = self.n_raciocinio = 0
        self.t_inicio = time.time(); self.t_primeira = 0.0
        mensagens = ([{"role": "system", "content": self.montar_sistema()}]
                     + self.mensagens_api())
        threading.Thread(
            target=self.pedir,
            args=(mensagens, dict(self.cfg["extra"]), self._config_api_snapshot()),
            daemon=True,
        ).start()
        return "break"

    def pedir(self, mensagens, extra, config=None):
        config = config or self._config_api_snapshot()
        try:
            for tipo, valor in self.roteador_api.stream(
                mensagens, config, config.get("perfil", "auto"), extra,
            ):
                if tipo == "chunk":
                    self.fila.put(("trecho", valor))
                elif tipo == "provider":
                    self.fila.put(("fonte", valor))
                elif tipo == "fallback":
                    self.fila.put(("fallback", valor))
                elif tipo == "done":
                    self.fila.put(("rota", valor))
            self.fila.put(("fim", None))
        except api_router.ErroRoteador as erro:
            self.fila.put(("erro", str(erro)))
        except Exception as erro:
            self.fila.put(("erro", f"Erro de API: {type(erro).__name__}: {erro}"))

    def processar_fila(self):
        try:
            while True:
                tipo, valor = self.fila.get_nowait()
                if tipo == "alternar": self.alternar()
                elif tipo == "screenshot": self._processar_screenshot(valor)
                elif tipo == "voz": self._processar_voz(valor)
                elif tipo == "voz_erro": self._erro_voz(valor)
                elif tipo == "fim_fala": self._fim_fala()
                elif tipo == "fonte":
                    self.fonte_resposta = valor
                    self._atualizar_status_topo(valor)
                elif tipo == "fallback":
                    self.lbl_stats.config(text=valor)
                elif tipo == "rota":
                    self.fonte_resposta = valor
                elif tipo == "raciocinio": self.n_raciocinio += 1
                elif tipo == "trecho":
                    if not self.n_trechos: self.t_primeira = time.time() - self.t_inicio
                    self.n_trechos += 1; self.resposta += valor
                    visivel = self.resposta.split("[[", 1)[0]
                    novo = visivel[self._mostrado:]
                    if novo: self.escrever(novo, "ia"); self._mostrado = len(visivel)
                elif tipo == "fim": self._concluir()
                elif tipo == "acao_resultado":
                    self._render_resultado(valor); self.agente_passo_concluido(continuar=True)
                elif tipo == "erro":
                    self.escrever(f"\n{valor}\n\n", "erro")
                    if self.atual["mensagens"] and self.atual["mensagens"][-1]["role"] == "user":
                        self.atual["mensagens"].pop()
                    self._terminar("")
        except queue.Empty: pass
        self.root.after(50, self.processar_fila)

    def _concluir(self):
        bruto = self.resposta
        m_ag = RE_AGENTE.search(bruto); bloco_agente = None
        if m_ag:
            try: bloco_agente = json.loads(m_ag.group(2).strip())
            except ValueError as e:
                self.escrever(f"JSON do agente inválido: {e}\n\n", "erro")
                bloco_agente = None
        sugestoes = [s.strip() for s in RE_LEMBRAR.findall(bruto)]
        limpo = RE_LEMBRAR.sub("", bruto).rstrip()
        if m_ag: limpo = (limpo[:m_ag.start()] + limpo[m_ag.end():]).rstrip()
        with self._editar():
            self.chat.delete("inicio_resp", "end-1c")
            if limpo.strip(): self._render_md(limpo)
            self._nova_linha(); self.chat.insert("end", "\n")
        self.chat.see("end")
        total = time.time() - self.t_inicio
        if not limpo.strip() and not bloco_agente:
            motivo = ("O modelo só mandou raciocínio." if self.n_raciocinio
                      else "O modelo não devolveu texto.")
            self.escrever(motivo + " Tente de novo ou troque com /modelo.\n\n", "erro")
            if self.atual["mensagens"] and self.atual["mensagens"][-1]["role"] == "user":
                self.atual["mensagens"].pop()
            self._terminar(""); return
        if limpo.strip():
            self.atual["mensagens"].append({"role": "assistant", "content": limpo})
            if self.atual["id"]: self.chats.salvar(self.atual)
            else: self.chats.salvar_sessao(self.atual["mensagens"])
        stats = (f"{PROVIDERS[self.cfg['provider']]['nome'].split()[0]} · "
                 f"1ª palavra {self.t_primeira:.1f}s · total {total:.1f}s · "
                 f"{self.n_trechos} tokens")
        if self.fonte_resposta:
            nome = self.fonte_resposta["nome"]
            modelo = self.fonte_resposta["modelo"]
            stats = f"{nome} · {modelo} · {self.fonte_resposta['perfil']} · " \
                    f"1ª palavra {self.t_primeira:.1f}s · total {total:.1f}s · " \
                    f"{self.n_trechos} tokens"
            self._atualizar_status_topo(self.fonte_resposta)
            if self.fonte_resposta.get("fallback"):
                self.nota(f"Resposta via fallback: {nome} · {modelo}")
        if self.n_raciocinio: stats += f" · raciocínio {self.n_raciocinio}"
        self.lbl_stats.config(text=stats)
        if bloco_agente is not None and self.cfg["agente_ativo"]:
            self._card_acao(bloco_agente); return
        self._terminar(stats)
        if (sugestoes and self.cfg["aprender"]
                and not any(sugestoes[0].lower() == i["texto"].lower()
                            for i in self.memoria.itens)):
            self._sugestao(sugestoes[0][:160])
        if self.cfg.get("auto_falar") and limpo.strip():
            self._falar_async(self._limpar_md_para_fala(limpo))

    def _sugestao(self, texto):
        quadro = tk.Frame(self.chat, bg=FUNDO_CAIXA, highlightthickness=1,
                          highlightbackground=BORDA)
        lbl = tk.Label(quadro, text=f"Guardar na memória?  \"{texto}\"", bg=FUNDO_CAIXA,
                       fg=TEXTO, wraplength=480, justify="left", font=("DejaVu Sans", 10))
        lbl.pack(side="left", padx=8, pady=6)
        botoes = []
        def fechar(msg):
            lbl.config(text=msg, fg=CINZA)
            for b in botoes: b.destroy()
        def sim(): self.memoria.adicionar(texto); fechar("Anotado")
        b_nao = self._botao(quadro, "Não", lambda: fechar("Ok, não guardei."))
        b_sim = self._botao(quadro, "Sim", sim, destaque=True)
        b_nao.pack(side="right", padx=(0, 8), pady=4)
        b_sim.pack(side="right", padx=4, pady=4)
        botoes.extend([b_sim, b_nao]); self.janelas.append(quadro)
        with self._editar():
            self._nova_linha()
            self.chat.window_create("end-1c", window=quadro, padx=4, pady=2)
            self.chat.insert("end", "\n\n")
        self.chat.see("end")

    def _terminar(self, stats):
        self.ocupado = False
        if stats: self.lbl_stats.config(text=stats)

    def _tic(self):
        if self.ocupado:
            dt = time.time() - self.t_inicio
            if self.n_trechos: txt = f"Escrevendo... {self.n_trechos} tokens · {dt:.1f}s"
            elif self.n_raciocinio: txt = f"Raciocinando... {dt:.1f}s"
            else: txt = f"Esperando... {dt:.1f}s"
            self.lbl_stats.config(text=txt)
        self.root.after(200, self._tic)

    def _loop_tempo_real(self):
        caminho = "/tmp/assistente_ultimo.png"
        while not self._parar_tempo_real.is_set():
            intervalo = int(self.cfg.get("tempo_real_segundos", 0))
            if intervalo <= 0:
                self._parar_tempo_real.wait(2); continue
            try:
                c = capturar_tela()
                if c and c != caminho:
                    try: os.replace(c, caminho)
                    except OSError: pass
            except Exception: pass
            self._parar_tempo_real.wait(intervalo)

    def rodar(self):
        threading.Thread(target=servidor, args=(self.fila,), daemon=True).start()
        threading.Thread(target=self._loop_tempo_real, daemon=True).start()
        try: self.root.mainloop()
        finally:
            self._parar_tempo_real.set()
            self._encerrar_sintese_voz()
            try: os.remove(SOCKET)
            except OSError: pass
            self.roteador_api.fechar()


def pedir_alternar():
    if os.name == "nt" or not hasattr(socket, "AF_UNIX"):
        return False

    s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    try:
        s.connect(SOCKET)
        s.sendall(b"toggle")
        return True
    except OSError:
        return False
    finally:
        s.close()


def servidor(fila):
    if os.name == "nt" or not hasattr(socket, "AF_UNIX"):
        return

    try:
        os.remove(SOCKET)
    except OSError:
        pass

    srv = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    srv.bind(SOCKET)
    srv.listen(1)
    while True:
        conn, _ = srv.accept()
        with conn:
            conn.recv(16)
        fila.put(("alternar", None))


def main():
    if pedir_alternar():
        return
    App().rodar()


if __name__ == "__main__":
    main()
