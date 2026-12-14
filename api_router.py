"""Seleção e transporte resiliente para provedores de modelos de chat."""

import http.client
import json
import os
import re
import socket
import threading
import urllib.parse
from dataclasses import dataclass


PROVIDERS = {
    "nvidia": {
        "nome": "NVIDIA",
        "base_url": "https://integrate.api.nvidia.com/v1",
        "chave_env": "NVIDIA_API_KEY",
        "modelo_padrao": "google/gemma-4-31b-it",
        "modelos_perfil": {
            "rapido": "google/gemma-4-31b-it",
            "pesado": "google/gemma-4-31b-it",
        },
        "formato": "openai", "visao": True,
        "como_obter": "https://build.nvidia.com", "prefixo": "nvapi-",
    },
    "google": {
        "nome": "Google Gemini",
        "base_url": "https://generativelanguage.googleapis.com/v1beta/openai",
        "chave_env": "GEMINI_API_KEY",
        "modelo_padrao": "gemini-3.8-flash",
        "modelos_perfil": {
            "rapido": "gemini-3.8-flash",
            "pesado": "gemini-2.5-pro",
        },
        "formato": "openai", "visao": True,
        "como_obter": "https://aistudio.google.com/apikey", "prefixo": "AIza",
    },
    "openai": {
        "nome": "OpenAI",
        "base_url": "https://api.openai.com/v1",
        "chave_env": "OPENAI_API_KEY",
        "modelo_padrao": "gpt-4o-mini",
        "modelos_perfil": {"rapido": "gpt-4o-mini", "pesado": "gpt-4.1"},
        "formato": "openai", "visao": True,
        "como_obter": "https://platform.openai.com/api-keys", "prefixo": "sk-",
    },
    "anthropic": {
        "nome": "Anthropic Claude",
        "base_url": "https://api.anthropic.com/v1",
        "chave_env": "ANTHROPIC_API_KEY",
        "modelo_padrao": "claude-3-5-sonnet-latest",
        "modelos_perfil": {
            "rapido": "claude-3-5-haiku-latest",
            "pesado": "claude-3-5-sonnet-latest",
        },
        "formato": "anthropic", "visao": True,
        "como_obter": "https://console.anthropic.com/settings/keys", "prefixo": "sk-ant-",
    },
    "groq": {
        "nome": "Groq",
        "base_url": "https://api.groq.com/openai/v1",
        "chave_env": "GROQ_API_KEY",
        "modelo_padrao": "openai/gpt-oss-120b",
        "modelos_perfil": {
            "rapido": "openai/gpt-oss-120b",
            "pesado": "openai/gpt-oss-120b",
        },
        "formato": "openai", "visao": False,
        "como_obter": "https://console.groq.com/keys", "prefixo": "gsk_",
    },
    "deepseek": {
        "nome": "DeepSeek",
        "base_url": "https://api.deepseek.com/v1",
        "chave_env": "DEEPSEEK_API_KEY",
        "modelo_padrao": "deepseek-chat",
        "modelos_perfil": {"rapido": "deepseek-chat", "pesado": "deepseek-reasoner"},
        "formato": "openai", "visao": False,
        "como_obter": "https://platform.deepseek.com/api_keys", "prefixo": "sk-",
    },
    "openrouter": {
        "nome": "OpenRouter",
        "base_url": "https://openrouter.ai/api/v1",
        "chave_env": "OPENROUTER_API_KEY",
        "modelo_padrao": "google/gemini-2.0-flash-001",
        "modelos_perfil": {
            "rapido": "google/gemini-2.0-flash-001",
            "pesado": "anthropic/claude-3.5-sonnet",
        },
        "formato": "openai", "visao": True,
        "como_obter": "https://openrouter.ai/keys", "prefixo": "sk-or-",
    },
    "ollama": {
        "nome": "Ollama (local)",
        "base_url": "http://localhost:11434/v1",
        "chave_env": "OLLAMA_API_KEY",
        "modelo_padrao": "llama3.2",
        "modelos_perfil": {"rapido": "llama3.2", "pesado": "qwen2.5-coder:14b"},
        "formato": "openai", "visao": False,
        "como_obter": "https://ollama.com", "prefixo": "",
    },
}

ORDEM_PADRAO = ("nvidia", "google", "groq", "openrouter", "deepseek",
                "openai", "anthropic", "ollama")
TIMEOUTS = {
    "rapido": (4, 12),
    "pesado": (6, 25),
}
PERFIS = {"auto", "rapido", "pesado"}
ERROS_RECUPERAVEIS_HTTP = {401, 403, 404, 408, 409, 425, 429, 500, 502, 503, 504}


def normalizar_config(dados=None, environ=None):
    """Normaliza o formato atual e o formato legado sem descartar outras opções."""
    dados = dados if isinstance(dados, dict) else {}
    environ = os.environ if environ is None else environ
    config = dict(dados)
    provider = config.get("provider")
    if not isinstance(provider, str) or provider not in PROVIDERS:
        provider = "nvidia"
    chaves = config.get("chaves")
    chaves = dict(chaves) if isinstance(chaves, dict) else {}
    chave_legada = config.get("chave")
    if isinstance(chave_legada, str) and chave_legada.strip():
        if not chaves.get(provider):
            chaves[provider] = chave_legada.strip()
    for nome, info in PROVIDERS.items():
        env_key = environ.get(info["chave_env"], "")
        if not chaves.get(nome) and env_key:
            chaves[nome] = env_key
    modelos = config.get("modelos")
    modelos = dict(modelos) if isinstance(modelos, dict) else {}
    if isinstance(config.get("modelo"), str) and config["modelo"].strip():
        if not modelos.get(provider):
            modelos[provider] = config["modelo"].strip()
    modelos_perfil = config.get("modelos_perfil")
    modelos_perfil = modelos_perfil if isinstance(modelos_perfil, dict) else {}
    modelos_perfil = {
        perfil: dict(modelos_perfil.get(perfil, {}))
        if isinstance(modelos_perfil.get(perfil), dict) else {}
        for perfil in ("rapido", "pesado")
    }
    if modelos.get("google") == "gemini-2.0-flash":
        modelos["google"] = PROVIDERS["google"]["modelo_padrao"]
    for perfil in ("rapido", "pesado"):
        if modelos_perfil[perfil].get("google") == "gemini-2.0-flash":
            modelos_perfil[perfil]["google"] = PROVIDERS["google"]["modelo_padrao"]
    # Modelos desligados pelo provedor: migra a config salva para o padrao novo.
    if modelos.get("groq") == "llama-3.3-70b-versatile":
        modelos["groq"] = PROVIDERS["groq"]["modelo_padrao"]
    for perfil in ("rapido", "pesado"):
        if modelos_perfil[perfil].get("groq") == "llama-3.3-70b-versatile":
            modelos_perfil[perfil]["groq"] = PROVIDERS["groq"]["modelos_perfil"][perfil]
    roteador = config.get("roteador")
    roteador = dict(roteador) if isinstance(roteador, dict) else {}
    prioridade = roteador.get("prioridade", [])
    if not isinstance(prioridade, list):
        prioridade = []
    prioridade = [p for p in prioridade if isinstance(p, str) and p in PROVIDERS]
    config.update({
        "provider": provider,
        "chaves": chaves,
        "modelos": modelos,
        "modelos_perfil": modelos_perfil,
        "perfil": config.get("perfil")
        if isinstance(config.get("perfil"), str) and config["perfil"] in PERFIS
        else "auto",
        "roteador": {
            "ativo": bool(roteador.get("ativo", True)),
            "prioridade": prioridade,
        },
    })
    return config


def detectar_perfil(mensagens, perfil="auto"):
    if perfil in {"rapido", "pesado"}:
        return perfil
    mensagens_usuario = [
        mensagem for mensagem in mensagens if mensagem.get("role") == "user"
    ]
    mensagens_pedido = mensagens_usuario[-1:] or list(mensagens[-1:])
    texto = []
    tem_imagem = False
    for mensagem in mensagens_pedido:
        conteudo = mensagem.get("content", "")
        if isinstance(conteudo, str):
            texto.append(conteudo)
        elif isinstance(conteudo, list):
            for parte in conteudo:
                if parte.get("type") == "image_url":
                    tem_imagem = True
                elif parte.get("type") == "text":
                    texto.append(parte.get("text", ""))
    pedido = " ".join(texto).casefold()
    palavras_complexas = (
        "analise", "análise", "explique detalhadamente", "compare", "implemente",
        "depure", "debug", "arquitetura", "refatore", "código", "codigo",
        "programa", "projeto", "passo a passo", "complexo",
    )
    return "pesado" if (
        tem_imagem or len(pedido) > 700
        or any(palavra in pedido for palavra in palavras_complexas)
    ) else "rapido"


@dataclass(frozen=True)
class Candidato:
    provider: str
    modelo: str
    chave: str
    base_url: str
    formato: str
    visao: bool


def selecionar_candidatos(config, perfil, mensagens=()):
    config = normalizar_config(config)
    if perfil not in {"rapido", "pesado"}:
        perfil = detectar_perfil(mensagens, perfil)
    primary = config["provider"]
    roteador = config["roteador"]
    ordenados = [primary]
    if roteador["ativo"]:
        ordenados.extend(roteador["prioridade"])
        ordenados.extend(ORDEM_PADRAO)
    nomes = list(dict.fromkeys(p for p in ordenados if p in PROVIDERS))
    precisa_visao = False
    for mensagem in mensagens:
        conteudo = mensagem.get("content")
        if isinstance(conteudo, list) and any(
            item.get("type") == "image_url" for item in conteudo
        ):
            precisa_visao = True
            break
    candidatos = []
    for nome in nomes:
        info = PROVIDERS[nome]
        chave = config["chaves"].get(nome, "")
        if nome != "ollama" and not chave:
            continue
        if precisa_visao and not info["visao"]:
            continue
        especificos = config["modelos_perfil"].get(perfil, {})
        modelo = especificos.get(nome) or config["modelos"].get(nome)
        modelo = modelo or info["modelos_perfil"].get(perfil) or info["modelo_padrao"]
        candidatos.append(Candidato(
            provider=nome,
            modelo=modelo,
            chave=chave or "ollama",
            base_url=info["base_url"],
            formato=info["formato"],
            visao=info["visao"],
        ))
        if not roteador["ativo"]:
            break
    return candidatos


class ErroTentativa(Exception):
    def __init__(self, provider, mensagem, recuperavel=True):
        super().__init__(mensagem)
        self.provider = provider
        self.recuperavel = recuperavel


class ErroRoteador(Exception):
    pass


def _anthropic_message(mensagem):
    role = "user" if mensagem.get("role") in {"tool", "system"} else mensagem.get("role", "user")
    conteudo = mensagem.get("content", "")
    if isinstance(conteudo, str):
        return {"role": role, "content": conteudo}
    blocos = []
    for parte in conteudo:
        if parte.get("type") == "text":
            blocos.append({"type": "text", "text": parte.get("text", "")})
        elif parte.get("type") == "image_url":
            url = parte.get("image_url", {}).get("url", "")
            if url.startswith("data:"):
                cabecalho, base64_data = url.split(",", 1)
                mime = cabecalho.split(";")[0].removeprefix("data:")
                blocos.append({
                    "type": "image",
                    "source": {
                        "type": "base64", "media_type": mime, "data": base64_data,
                    },
                })
    return {"role": role, "content": blocos}


def _montar_requisicao(candidato, mensagens, extra):
    if candidato.formato == "anthropic":
        sistemas = [m.get("content", "") for m in mensagens if m.get("role") == "system"]
        mensagens_api = [
            _anthropic_message(m) for m in mensagens if m.get("role") != "system"
        ]
        corpo = {
            "model": candidato.modelo,
            "max_tokens": 2048,
            "messages": mensagens_api,
            "stream": True,
            "temperature": 0.5,
        }
        if sistemas:
            corpo["system"] = "\n\n".join(sistemas)
        url = candidato.base_url.rstrip("/") + "/messages"
        headers = {
            "x-api-key": candidato.chave,
            "anthropic-version": "2023-06-01",
            "Content-Type": "application/json",
            "Accept": "text/event-stream",
        }
    else:
        corpo = {
            "model": candidato.modelo,
            "messages": mensagens,
            "stream": True,
            "max_tokens": 2048,
            "temperature": 0.5,
        }
        # gpt-oss na Groq as vezes tenta chamar ferramentas internas sozinho
        # ("Tool choice is none, but model called a tool"); raciocinio baixo evita.
        if "groq.com" in candidato.base_url and candidato.modelo.startswith("openai/gpt-oss"):
            corpo["reasoning_effort"] = "low"
        url = candidato.base_url.rstrip("/") + "/chat/completions"
        headers = {
            "Authorization": f"Bearer {candidato.chave}",
            "Content-Type": "application/json",
            "Accept": "text/event-stream",
        }
    corpo.update(extra)
    return url, headers, json.dumps(corpo).encode("utf-8")


class ApiRouter:
    """Roteador com conexões persistentes e fallback antes de vazar texto parcial."""

    def __init__(self):
        self._conexoes = {}
        self._lock = threading.RLock()

    def fechar(self):
        with self._lock:
            for conexao in self._conexoes.values():
                try:
                    conexao.close()
                except OSError:
                    pass
            self._conexoes.clear()

    def _descartar(self, chave):
        conexao = self._conexoes.pop(chave, None)
        if conexao is not None:
            try:
                conexao.close()
            except OSError:
                pass

    def aquecer(self, url, perfil="rapido"):
        partes = urllib.parse.urlsplit(url)
        chave = (partes.scheme, partes.netloc)
        timeout = TIMEOUTS.get(perfil, TIMEOUTS["rapido"])[0]
        classe = http.client.HTTPSConnection if partes.scheme == "https" else http.client.HTTPConnection
        try:
            with self._lock:
                conexao = self._conexoes.get(chave)
                if conexao is None:
                    conexao = classe(partes.netloc, timeout=timeout)
                    self._conexoes[chave] = conexao
                if conexao.sock is None:
                    conexao.connect()
        except (OSError, socket.timeout, http.client.HTTPException):
            with self._lock:
                self._descartar(chave)

    def _abrir(self, candidato, mensagens, extra, perfil):
        url, headers, body = _montar_requisicao(candidato, mensagens, extra)
        partes = urllib.parse.urlsplit(url)
        caminho = partes.path + (("?" + partes.query) if partes.query else "")
        chave_conexao = (partes.scheme, partes.netloc)
        connect_timeout, read_timeout = TIMEOUTS[perfil]
        classe = http.client.HTTPSConnection if partes.scheme == "https" else http.client.HTTPConnection
        try:
            conexao = self._conexoes.get(chave_conexao)
            if conexao is None:
                conexao = classe(partes.netloc, timeout=connect_timeout)
                self._conexoes[chave_conexao] = conexao
            else:
                conexao.timeout = connect_timeout
                if conexao.sock is not None:
                    conexao.sock.settimeout(connect_timeout)
            conexao.request("POST", caminho, body=body, headers=headers)
            if conexao.sock is not None:
                conexao.sock.settimeout(read_timeout)
            resposta = conexao.getresponse()
        except (OSError, socket.timeout, http.client.HTTPException) as erro:
            self._descartar(chave_conexao)
            raise ErroTentativa(candidato.provider, f"timeout/rede ({type(erro).__name__})") from erro
        if resposta.status != 200:
            status = resposta.status
            resposta.read(1200)
            self._descartar(chave_conexao)
            recuperavel = (
                status in ERROS_RECUPERAVEIS_HTTP or status == 404
                or 500 <= status <= 599
            )
            causas = {
                401: "chave inválida",
                403: "acesso negado",
                404: "modelo/endpoint indisponível",
                408: "timeout",
                429: "limite de requisições",
            }
            causa = causas.get(status, "erro do provedor")
            raise ErroTentativa(
                candidato.provider, f"{causa} (HTTP {status})", recuperavel,
            )
        return resposta, chave_conexao

    @staticmethod
    def _eventos_stream(resposta, formato):
        for linha in resposta:
            linha = linha.decode("utf-8", errors="replace").strip()
            if not linha.startswith("data:"):
                continue
            dado = linha[5:].strip()
            if dado == "[DONE]":
                break
            if not dado:
                continue
            try:
                evento = json.loads(dado)
            except ValueError:
                continue
            if formato == "anthropic":
                if evento.get("type") == "error":
                    erro = evento.get("error", {}).get("message", "erro no stream")
                    raise ErroTentativa("anthropic", erro)
                delta = evento.get("delta") or {}
                if delta.get("type") == "text_delta" and delta.get("text"):
                    yield delta["text"]
                if evento.get("type") == "message_stop":
                    break
            else:
                if evento.get("error"):
                    erro = evento["error"]
                    raise ErroTentativa(
                        "openai", erro.get("message", "erro no stream"),
                    )
                choices = evento.get("choices") or []
                if choices:
                    delta = choices[0].get("delta") or {}
                    texto = delta.get("content")
                    if isinstance(texto, str) and texto:
                        yield texto
        resposta.read()

    def stream(self, mensagens, config, perfil="auto", extra=None):
        config = normalizar_config(config)
        perfil = detectar_perfil(mensagens, perfil or config["perfil"])
        candidatos = selecionar_candidatos(config, perfil, mensagens)
        if not candidatos:
            raise ErroRoteador("Nenhum provedor configurado com chave disponível.")
        extra = extra if isinstance(extra, dict) else {}
        erros = []
        for indice, candidato in enumerate(candidatos):
            falha = None
            try:
                with self._lock:
                    resposta, chave_conexao = self._abrir(
                        candidato, mensagens, extra, perfil,
                    )
                    chunks_emitidos = 0
                    yield ("provider", {
                        "provider": candidato.provider,
                        "nome": PROVIDERS[candidato.provider]["nome"],
                        "modelo": candidato.modelo,
                        "perfil": perfil,
                        "fallback": (
                            indice > 0 or bool(erros)
                            or candidato.provider != config["provider"]
                        ),
                    })
                    try:
                        for texto in self._eventos_stream(resposta, candidato.formato):
                            chunks_emitidos += 1
                            yield ("chunk", texto)
                    except (OSError, socket.timeout, http.client.HTTPException) as erro:
                        self._descartar(chave_conexao)
                        falha = ErroTentativa(
                            candidato.provider, f"timeout/rede ({type(erro).__name__})",
                        )
                    except ErroTentativa as erro:
                        self._descartar(chave_conexao)
                        falha = ErroTentativa(
                            candidato.provider, str(erro), erro.recuperavel,
                        )
                    if falha is None:
                        yield ("done", {
                            "provider": candidato.provider,
                            "nome": PROVIDERS[candidato.provider]["nome"],
                            "modelo": candidato.modelo,
                            "perfil": perfil,
                            "fallback": (
                                indice > 0 or bool(erros)
                                or candidato.provider != config["provider"]
                            ),
                        })
                        return
                    if chunks_emitidos:
                        raise ErroRoteador(
                            f"Conexão interrompida com {PROVIDERS[candidato.provider]['nome']}."
                        )
            except ErroTentativa as erro:
                falha = erro
            if falha is None:
                continue
            erros.append(
                f"{PROVIDERS.get(falha.provider, {}).get('nome', falha.provider)}: {falha}"
            )
            if not falha.recuperavel:
                raise ErroRoteador("; ".join(erros)) from falha
            if indice + 1 < len(candidatos):
                proximo = PROVIDERS[candidatos[indice + 1].provider]["nome"]
                yield ("fallback", f"{erros[-1]}; tentando {proximo}.")
        raise ErroRoteador("Nenhum provedor respondeu. " + "; ".join(erros))
