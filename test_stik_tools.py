import os
import tempfile
import unittest
from unittest.mock import patch

import stik_tools


class FerramentasTests(unittest.TestCase):
    def test_comandos_de_consulta_sao_seguros_e_shell_nao(self):
        self.assertTrue(stik_tools.comando_e_seguro("ls -la"))
        self.assertTrue(stik_tools.comando_e_seguro("systemctl status"))
        self.assertFalse(stik_tools.comando_e_seguro("ls; rm -rf /tmp/teste"))
        self.assertFalse(stik_tools.comando_e_seguro("ls $(id)"))
        self.assertFalse(stik_tools.comando_e_seguro("find . -delete"))
        self.assertFalse(stik_tools.comando_e_seguro("sudo apt update"))

    @patch("stik_tools.subprocess.run")
    @patch("stik_tools.shutil.which", return_value="/usr/bin/ls")
    def test_comando_seguro_roda_sem_shell(self, _which, executar):
        executar.return_value.returncode = 0
        executar.return_value.stdout = "resultado\n"
        executar.return_value.stderr = ""

        resultado = stik_tools.executar_acao({
            "acao": "executar", "comando": "ls -la",
        })

        self.assertTrue(resultado["ok"])
        self.assertIn("resultado", resultado["saida"])
        args = executar.call_args.args[0]
        self.assertNotEqual(args[0], "bash")
        self.assertEqual(args[1:], ["-la"])

    def test_aprovacao_distingue_consulta_edicao_e_acao_critica(self):
        self.assertFalse(stik_tools.acao_requer_aprovacao({
            "acao": "ler", "caminho": "/tmp/exemplo",
        }))
        self.assertFalse(stik_tools.acao_requer_aprovacao({
            "acao": "abrir", "alvo": "firefox",
        }))
        self.assertTrue(stik_tools.acao_requer_aprovacao({
            "acao": "editar", "caminho": "/tmp/exemplo", "conteudo": "x",
        }))
        self.assertTrue(stik_tools.acao_requer_aprovacao({
            "acao": "executar", "comando": "sudo apt update",
        }))
        self.assertTrue(stik_tools.acao_requer_aprovacao({"acao": "suspender"}))

    def test_buscas_e_leitura_de_trecho(self):
        with tempfile.TemporaryDirectory() as pasta:
            caminho = os.path.join(pasta, "relatorio.txt")
            with open(caminho, "w", encoding="utf-8") as arquivo:
                arquivo.write("primeira\ntexto procurado\nterceira\n")

            nomes = stik_tools.executar_acao({
                "acao": "buscar_nome", "termo": "relatorio", "diretorio": pasta,
            })
            conteudo = stik_tools.executar_acao({
                "acao": "buscar_conteudo", "termo": "procurado", "diretorio": pasta,
            })
            trecho = stik_tools.executar_acao({
                "acao": "ler", "caminho": caminho, "inicio": 2, "linhas": 1,
            })

            self.assertTrue(nomes["ok"])
            self.assertIn("relatorio.txt", nomes["saida"])
            self.assertTrue(conteudo["ok"])
            self.assertIn("texto procurado", conteudo["saida"])
            self.assertTrue(trecho["ok"])
            self.assertEqual(trecho["saida"], "texto procurado\n")

    def test_validacao_e_informacao_de_disco(self):
        self.assertEqual(
            stik_tools.validar_acao({
                "acao": "ler", "caminho": "/tmp/exemplo", "inicio": 0,
            })[0],
            False,
        )
        resultado = stik_tools.executar_acao({
            "acao": "informacao_sistema", "categoria": "disco",
        })
        self.assertTrue(resultado["ok"])
        self.assertIn("GiB", resultado["saida"])


if __name__ == "__main__":
    unittest.main()
