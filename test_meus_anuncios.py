"""Simula leituras e gravações na Meta sem usar tokens ou contas reais."""
from unittest import TestCase
from unittest.mock import patch

from meus_anuncios import FalhaAnuncio, mudar_status


class StatusDosAnuncios(TestCase):
    def setUp(self):
        self.objetos = {
            "1": dict(id="1", account_id="88", adset_id="2", campaign_id="3", status="PAUSED"),
            "2": dict(id="2", account_id="88", campaign_id="3", status="PAUSED"),
            "3": dict(id="3", account_id="88", status="PAUSED"),
        }
        self.leituras = []
        self.escritas = []
        self.falha = None
        simular = patch("meus_anuncios._meta", side_effect=self.meta)
        simular.start()
        self.addCleanup(simular.stop)

    def meta(self, recurso, token, *, params=None, dados=None):
        if dados is None:
            self.assertFalse(self.escritas)
            self.leituras.append(recurso)
            return {k: self.objetos[recurso][k] for k in params["fields"].split(",")}
        self.escritas.append((recurso, dados["status"]))
        return {"success": recurso != self.falha}

    def alterar(self, status="ACTIVE"):
        return mudar_status("act_88", "simulado", "1", status)

    def test_ativa_os_tres(self):
        self.assertEqual(self.alterar(), {"status": "ACTIVE"})
        self.assertEqual(self.leituras, ["1", "2", "3"])
        self.assertEqual(self.escritas, [("1", "ACTIVE"), ("2", "ACTIVE"), ("3", "ACTIVE")])

    def test_anuncio_ativo_bloqueado_pela_campanha(self):
        self.objetos["1"]["status"] = self.objetos["2"]["status"] = "ACTIVE"
        self.alterar()
        self.assertEqual(self.escritas, [("3", "ACTIVE")])

    def test_pais_ativos_nao_recebem_post(self):
        self.objetos["2"]["status"] = self.objetos["3"]["status"] = "ACTIVE"
        self.alterar()
        self.assertEqual(self.escritas, [("1", "ACTIVE")])

    def test_pausa_somente_anuncio(self):
        self.objetos["1"]["status"] = "ACTIVE"
        self.alterar("PAUSED")
        self.assertEqual(self.leituras, ["1"])
        self.assertEqual(self.escritas, [("1", "PAUSED")])

    def test_conta_estranha_em_qualquer_nivel(self):
        for chave in self.objetos:
            with self.subTest(chave=chave), patch.dict(self.objetos[chave], account_id="99"):
                with self.assertRaises(FalhaAnuncio) as erro:
                    self.alterar()
                self.assertEqual(erro.exception.codigo, 403)
                self.assertFalse(self.escritas)

    def test_vinculo_inconsistente(self):
        self.objetos["2"]["campaign_id"] = "4"
        with self.assertRaises(FalhaAnuncio):
            self.alterar()
        self.assertFalse(self.escritas)

    def test_pai_arquivado(self):
        self.objetos["3"]["status"] = "ARCHIVED"
        with self.assertRaises(FalhaAnuncio):
            self.alterar()
        self.assertFalse(self.escritas)

    def test_falha_parcial_interrompe_ativacao(self):
        self.falha = "2"
        with self.assertRaisesRegex(FalhaAnuncio, "Ativação parcial"):
            self.alterar()
        self.assertNotIn(("3", "ACTIVE"), self.escritas)
