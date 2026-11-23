import unittest
from unittest.mock import patch

import api_router


class RespostaSimulada:
    def __init__(self, eventos):
        self.eventos = iter(eventos)

    def __iter__(self):
        return self.eventos

    def read(self, *_args):
        return b""


class RouterSimulado(api_router.ApiRouter):
    def __init__(self, respostas):
        super().__init__()
        self.respostas = iter(respostas)
        self.tentativas = []

    def _abrir(self, candidato, _mensagens, _extra, _perfil):
        self.tentativas.append(candidato.provider)
        return next(self.respostas), (candidato.provider, "fake")

    def _descartar(self, _chave):
        pass


class ConexaoHttpSimulada:
    def __init__(self, status):
        self.status = status
        self.sock = None

    def request(self, *_args, **_kwargs):
        pass

    def getresponse(self):
        return self

    def read(self, *_args):
        return b""

    def close(self):
        pass


class ApiRouterTests(unittest.TestCase):
    def test_normaliza_configuracao_legada_e_ambiente(self):
        config = api_router.normalizar_config(
            {"chave": "chave-legada", "modelo": "modelo-antigo"},
            environ={"GEMINI_API_KEY": "chave-env"},
        )

        self.assertEqual(config["provider"], "nvidia")
        self.assertEqual(config["chaves"]["nvidia"], "chave-legada")
        self.assertEqual(config["chaves"]["google"], "chave-env")
        self.assertEqual(config["modelos"]["nvidia"], "modelo-antigo")
        self.assertEqual(config["perfil"], "auto")

    def test_seleciona_perfil_auto_pelo_tipo_de_pedido(self):
        rapido = [{"role": "user", "content": "Qual a hora?"}]
        pesado = [{"role": "user", "content": "Implemente um parser e explique a arquitetura."}]
        conversa_com_sistema = [
            {"role": "system", "content": "Use blocos de código para projetos e análises."},
            {"role": "user", "content": "Implemente uma API."},
            {"role": "assistant", "content": "Vou propor a arquitetura do projeto."},
            {"role": "user", "content": "Qual a hora?"},
        ]
        imagem = [{"role": "user", "content": [
            {"type": "image_url", "image_url": {"url": "data:image/png;base64,abc"}},
        ]}]

        self.assertEqual(api_router.detectar_perfil(rapido), "rapido")
        self.assertEqual(api_router.detectar_perfil(pesado), "pesado")
        self.assertEqual(api_router.detectar_perfil(conversa_com_sistema), "rapido")
        self.assertEqual(api_router.detectar_perfil(imagem), "pesado")

    def test_candidatos_respeitam_chaves_prioridade_modelo_e_visao(self):
        config = api_router.normalizar_config({
            "provider": "groq",
            "chaves": {"groq": "gsk-key", "google": "AIza-key"},
            "modelos_perfil": {"rapido": {"google": "modelo-customizado"}},
            "roteador": {"ativo": True, "prioridade": ["google"]},
        }, environ={})
        mensagens = [{"role": "user", "content": [
            {"type": "image_url", "image_url": {"url": "data:image/png;base64,abc"}},
        ]}]

        candidatos = api_router.selecionar_candidatos(config, "rapido", mensagens)

        self.assertEqual([item.provider for item in candidatos], ["google"])
        self.assertEqual(candidatos[0].modelo, "modelo-customizado")

    def test_config_legacy_preserva_modelo_se_nao_houver_modelo_de_perfil(self):
        config = api_router.normalizar_config({
            "provider": "google",
            "chave": "AIza-key",
            "modelo": "modelo-legado",
        }, environ={})
        candidatos = api_router.selecionar_candidatos(config, "rapido")

        self.assertEqual(candidatos[0].modelo, "modelo-legado")

    def test_config_legacy_preenche_chave_e_modelo_vazios(self):
        config = api_router.normalizar_config({
            "provider": "nvidia",
            "chave": "nvapi-legada",
            "modelo": "modelo-legado",
            "chaves": {"nvidia": ""},
            "modelos": {"nvidia": ""},
        }, environ={})

        self.assertEqual(config["chaves"]["nvidia"], "nvapi-legada")
        self.assertEqual(config["modelos"]["nvidia"], "modelo-legado")

    def test_fallback_recoveravel_ocorre_antes_de_emitir_texto(self):
        erro = b'data: {"error":{"message":"rate limit"}}\n'
        texto = b'data: {"choices":[{"delta":{"content":"resposta"}}]}\n'
        fim = b"data: [DONE]\n"
        router = RouterSimulado([
            RespostaSimulada([erro]),
            RespostaSimulada([texto, fim]),
        ])
        config = api_router.normalizar_config({
            "provider": "nvidia",
            "chaves": {"nvidia": "nvapi-key", "google": "AIza-key"},
            "roteador": {"ativo": True, "prioridade": ["google"]},
        }, environ={})

        eventos = list(router.stream(
            [{"role": "user", "content": "oi"}], config, "rapido",
        ))

        self.assertEqual(router.tentativas, ["nvidia", "google"])
        self.assertIn(("fallback", "NVIDIA: rate limit; tentando Google Gemini."), eventos)
        self.assertIn(("chunk", "resposta"), eventos)
        self.assertTrue(eventos[-1][1]["fallback"])

    def test_nao_tenta_outro_provedor_depois_de_emitir_texto(self):
        texto = b'data: {"choices":[{"delta":{"content":"parcial"}}]}\n'
        erro = b'data: {"error":{"message":"interrupcao"}}\n'
        router = RouterSimulado([RespostaSimulada([texto, erro])])
        config = api_router.normalizar_config({
            "provider": "nvidia",
            "chaves": {"nvidia": "nvapi-key", "google": "AIza-key"},
            "roteador": {"ativo": True, "prioridade": ["google"]},
        }, environ={})

        with self.assertRaisesRegex(api_router.ErroRoteador, "interrompida"):
            list(router.stream(
                [{"role": "user", "content": "oi"}], config, "rapido",
            ))

        self.assertEqual(router.tentativas, ["nvidia"])

    def test_classifica_rate_limit_e_5xx_como_recuperaveis(self):
        candidato = api_router.Candidato(
            provider="nvidia",
            modelo="modelo-teste",
            chave="nvapi-key",
            base_url="https://api.example.test/v1",
            formato="openai",
            visao=True,
        )
        for status, recuperavel in ((429, True), (503, True), (400, False)):
            router = api_router.ApiRouter()
            conexao = ConexaoHttpSimulada(status)
            with self.subTest(status=status), patch(
                "api_router.http.client.HTTPSConnection", return_value=conexao,
            ):
                with self.assertRaises(api_router.ErroTentativa) as contexto:
                    router._abrir(candidato, [], {}, "rapido")
                self.assertEqual(contexto.exception.recuperavel, recuperavel)


if __name__ == "__main__":
    unittest.main()
