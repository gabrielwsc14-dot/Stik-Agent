#!/usr/bin/env python3
"""Assistente rápido: uma janela de chat que abre e fecha com um atalho de teclado.

Como funciona o atalho: o programa roda em segundo plano. Você cadastra um atalho
nas configurações do seu desktop que executa `python3 assistente.py`. Se o
assistente já estiver aberto, esse comando só manda um aviso pra ele mostrar ou
esconder a janela. Isso funciona tanto em X11 quanto em Wayland.

As chaves ficam fora do código. O programa aceita as variáveis de ambiente e
~/.config/assistente/config.json; também mantém compatibilidade com o formato
antigo {"chave": "nvapi-...", "modelo": "..."}.
"""
import json
import os
import queue
import socket
import threading
import tkinter as tk
from tkinter import simpledialog
import api_router
import ui_theme

CONFIG = os.path.join(os.path.expanduser("~"), ".config", "assistente", "config.json")
SOCKET = os.path.join(os.environ.get("XDG_RUNTIME_DIR", "/tmp"), "assistente.sock")

PROMPT_SISTEMA = (
    "Você é um parceiro direto no Linux. Responda em português com clareza e no "
    "tamanho necessário: comece pela resposta, não narre passos óbvios nem repita "
    "resultados. Só detalhe quando isso ajudar ou o usuário pedir. Explique comandos "
    "ou código em poucas palavras."
)

FUNDO = ui_theme.BG
FUNDO_CAIXA = ui_theme.SURFACE
TEXTO = ui_theme.TEXT
CINZA = ui_theme.MUTED
DESTAQUE = ui_theme.ACCENT
VERDE = ui_theme.SUCCESS
VERMELHO = ui_theme.ERROR


def carregar_config():
    dados = {}
    try:
        with open(CONFIG, encoding="utf-8") as f:
            lido = json.load(f)
            if isinstance(lido, dict):
                dados = lido
    except (OSError, ValueError):
        pass
    cfg = api_router.normalizar_config(dados)
    provider = cfg["provider"]
    cfg["chave"] = cfg["chaves"].get(provider, "")
    cfg["modelo"] = (
        cfg["modelos"].get(provider)
        or api_router.PROVIDERS[provider]["modelo_padrao"]
    )
    return cfg


def salvar_chave(chave):
    """Guarda a chave ativa sem descartar as demais opções do usuário."""
    dados = {}
    try:
        with open(CONFIG, encoding="utf-8") as f:
            dados = json.load(f)
    except (OSError, ValueError):
        pass
    if not isinstance(dados, dict):
        dados = {}
    provider = dados.get("provider", "nvidia")
    for nome, info in api_router.PROVIDERS.items():
        if info["prefixo"] and chave.startswith(info["prefixo"]):
            provider = nome
            break
    else:
        if chave.startswith("sk-"):
            provider = "openai"
    chaves = dados.get("chaves")
    chaves = dict(chaves) if isinstance(chaves, dict) else {}
    chaves[provider] = chave
    dados["provider"] = provider
    dados["chaves"] = chaves
    dados["chave"] = chave
    modelos = dados.get("modelos")
    modelos = dict(modelos) if isinstance(modelos, dict) else {}
    dados["modelo"] = modelos.get(
        provider, api_router.PROVIDERS[provider]["modelo_padrao"],
    )
    os.makedirs(os.path.dirname(CONFIG), exist_ok=True)
    with open(CONFIG, "w", encoding="utf-8") as f:
        json.dump(dados, f, indent=2)
    os.chmod(CONFIG, 0o600)


def pedir_alternar():
    """Se já existe um assistente rodando, manda ele mostrar/esconder a janela."""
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
    """Fica escutando os avisos de 'alternar' vindos de novas execuções."""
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


class App:
    def __init__(self):
        self.cfg = carregar_config()
        self.roteador_api = api_router.ApiRouter()
        self.historico = []  # sem a mensagem de sistema
        self.fila = queue.Queue()
        self.ocupado = False
        self.resposta = ""
        self.fonte_resposta = None

        self.root = tk.Tk()
        self.root.title("Assistente")
        ui_theme.configure(self.root)
        self.root.attributes("-topmost", True)
        largura, altura = 720, 520
        x = (self.root.winfo_screenwidth() - largura) // 2
        y = self.root.winfo_screenheight() // 6
        self.root.geometry(f"{largura}x{altura}+{x}+{y}")
        self.root.minsize(420, 320)

        if not any(self.cfg["chaves"].values()) and self.cfg["provider"] != "ollama":
            self.root.withdraw()
            chave = simpledialog.askstring(
                "Assistente",
                "Cole a chave de qualquer provedor compatível (NVIDIA nvapi-, "
                "Gemini AIza, OpenAI sk- ou Anthropic sk-ant-):",
                parent=self.root,
            )
            if chave and chave.strip():
                self.cfg["chave"] = chave.strip()
                salvar_chave(self.cfg["chave"])
                self.cfg = carregar_config()

        self.montar_interface()

        self.root.protocol("WM_DELETE_WINDOW", self.esconder)
        self.root.bind("<Escape>", lambda e: self.esconder())
        self.root.bind("<Control-l>", lambda e: self.limpar())
        self.root.after(50, self.processar_fila)
        self.mostrar()

    def montar_interface(self):
        fonte = ("DejaVu Sans", 11)

        quadro = tk.Frame(self.root, bg=FUNDO)
        quadro.pack(fill="both", expand=True, padx=12, pady=(12, 6))
        barra = tk.Scrollbar(quadro)
        barra.pack(side="right", fill="y")
        self.chat = tk.Text(
            quadro, wrap="word", bg=FUNDO, fg=TEXTO, font=fonte, bd=0, height=1,
            highlightthickness=0, padx=6, pady=6, state="disabled",
            yscrollcommand=barra.set, cursor="arrow",
        )
        self.chat.pack(side="left", fill="both", expand=True)
        barra.config(command=self.chat.yview)
        self.chat.tag_config("rotulo", foreground=DESTAQUE, font=(fonte[0], 9, "bold"))
        self.chat.tag_config("voce", foreground=VERDE)
        self.chat.tag_config("ia", foreground=TEXTO)
        self.chat.tag_config("erro", foreground=VERMELHO)
        self.chat.tag_config("dica", foreground=CINZA, font=(fonte[0], 9))

        self.entrada = tk.Text(
            self.root, height=3, wrap="word", bg=FUNDO_CAIXA, fg=TEXTO,
            insertbackground=TEXTO, font=fonte, bd=0, highlightthickness=1,
            highlightbackground=FUNDO_CAIXA, highlightcolor=DESTAQUE, padx=8, pady=8,
        )
        self.entrada.pack(fill="x", padx=12, pady=(0, 4))
        self.entrada.bind("<Return>", self.enviar)
        self.entrada.bind("<Shift-Return>", lambda e: None)  # quebra de linha normal

        provider = api_router.PROVIDERS[self.cfg["provider"]]
        modelo = (
            self.cfg["modelos_perfil"].get("rapido", {}).get(self.cfg["provider"])
            or self.cfg["modelos"].get(self.cfg["provider"])
            or provider["modelos_perfil"]["rapido"]
        )
        self.status = tk.Label(
            self.root,
            text=f"{provider['nome']} · {modelo} · {self.cfg['perfil']} · "
                 "Enter envia · Shift+Enter nova linha · Ctrl+L limpa · Esc esconde",
            bg=FUNDO, fg=CINZA, font=(fonte[0], 9), anchor="w",
        )
        self.status.pack(fill="x", padx=14, pady=(0, 8))

        if not any(self.cfg["chaves"].values()) and self.cfg["provider"] != "ollama":
            self.escrever(
                "Configure uma chave de API em ~/.config/assistente/config.json ou "
                "use Ollama local.\n\n",
                "erro",
            )

    # ---------- janela ----------
    def mostrar(self):
        self.root.deiconify()
        self.root.lift()
        self.root.focus_force()
        self.entrada.focus_set()

    def esconder(self):
        self.root.withdraw()

    def alternar(self):
        if self.root.state() == "withdrawn":
            self.mostrar()
        else:
            self.esconder()

    # ---------- chat ----------
    def escrever(self, texto, tag):
        self.chat.config(state="normal")
        self.chat.insert("end", texto, tag)
        self.chat.config(state="disabled")
        self.chat.see("end")

    def limpar(self):
        if self.ocupado:
            return
        self.historico.clear()
        self.chat.config(state="normal")
        self.chat.delete("1.0", "end")
        self.chat.config(state="disabled")

    def enviar(self, _evento=None):
        if self.ocupado:
            return "break"
        texto = self.entrada.get("1.0", "end").strip()
        if not texto:
            return "break"
        if not self._tem_provedor_configurado():
            self.escrever("Configure a chave da API primeiro (veja a mensagem acima).\n\n", "erro")
            return "break"

        self.entrada.delete("1.0", "end")
        self.escrever("Você\n", "rotulo")
        self.escrever(texto + "\n\n", "voce")
        self.escrever("Assistente\n", "rotulo")

        self.historico.append({"role": "user", "content": texto})
        self.ocupado = True
        self.resposta = ""
        self.fonte_resposta = None
        self.status.config(text="Pensando...")
        mensagens = [{"role": "system", "content": PROMPT_SISTEMA}] + self.historico[-20:]
        threading.Thread(
            target=self.pedir,
            args=(mensagens, self._config_api_snapshot()),
            daemon=True,
        ).start()
        return "break"

    def _config_api_snapshot(self):
        cfg = api_router.normalizar_config(self.cfg)
        cfg["chaves"] = dict(cfg["chaves"])
        cfg["modelos"] = dict(cfg["modelos"])
        cfg["modelos_perfil"] = {
            perfil: dict(modelos)
            for perfil, modelos in cfg["modelos_perfil"].items()
        }
        cfg["roteador"] = dict(cfg["roteador"])
        return cfg

    def _tem_provedor_configurado(self):
        return bool(api_router.selecionar_candidatos(
            self._config_api_snapshot(), self.cfg.get("perfil", "auto"),
        ))

    def pedir(self, mensagens, config=None):
        config = config or self._config_api_snapshot()
        try:
            for tipo, valor in self.roteador_api.stream(
                mensagens, config, config.get("perfil", "auto"),
            ):
                if tipo == "chunk":
                    self.fila.put(("trecho", valor))
                elif tipo in {"provider", "done"}:
                    self.fila.put(("fonte", valor))
                elif tipo == "fallback":
                    self.fila.put(("fallback", valor))
            self.fila.put(("fim", None))
        except api_router.ErroRoteador as erro:
            self.fila.put(("erro", str(erro)))
        except Exception as erro:
            self.fila.put(("erro", f"Erro de API: {type(erro).__name__}: {erro}"))

    def processar_fila(self):
        """Roda na thread principal; é o único lugar que mexe na interface."""
        try:
            while True:
                tipo, valor = self.fila.get_nowait()
                if tipo == "alternar":
                    self.alternar()
                elif tipo == "trecho":
                    self.resposta += valor
                    self.escrever(valor, "ia")
                elif tipo == "fonte":
                    self.fonte_resposta = valor
                elif tipo == "fallback":
                    self.status.config(text=valor)
                elif tipo == "fim":
                    self.historico.append({"role": "assistant", "content": self.resposta})
                    self.escrever("\n\n", "ia")
                    self.terminar()
                elif tipo == "erro":
                    self.escrever(f"\n{valor}\n\n", "erro")
                    if self.historico and self.historico[-1]["role"] == "user":
                        self.historico.pop()  # deixa tentar de novo
                    self.terminar()
        except queue.Empty:
            pass
        self.root.after(50, self.processar_fila)

    def terminar(self):
        self.ocupado = False
        if self.fonte_resposta:
            nome = self.fonte_resposta["nome"]
            modelo = self.fonte_resposta["modelo"]
            fallback = " · fallback" if self.fonte_resposta.get("fallback") else ""
            self.status.config(text=f"{nome} · {modelo}{fallback}")
        else:
            self.status.config(
                text="Enter envia · Shift+Enter nova linha · Ctrl+L limpa · Esc esconde"
            )

    def rodar(self):
        threading.Thread(target=servidor, args=(self.fila,), daemon=True).start()
        try:
            self.root.mainloop()
        finally:
            try:
                os.remove(SOCKET)
            except OSError:
                pass
            self.roteador_api.fechar()


def main():
    if pedir_alternar():
        return
    App().rodar()


if __name__ == "__main__":
    main()
