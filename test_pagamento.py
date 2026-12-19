from unittest.mock import patch

import pytest
import requests

from pagamento import CachePagamento, classificar_pagamento
from test_publicacao import carregar_app


def pre_pago(**detalhes):
    return {"is_prepay_account": True, "funding_source_details": detalhes, "balance": "998877"}


@pytest.mark.parametrize("texto", ["Saldo disponível: R$ 1.234,56", "Available funds: $345.67", "R$ 0,00"])
def test_saldo_localizado(texto):
    perfil = classificar_pagamento(pre_pago(display_string=texto, type=999))
    assert perfil == {"estado": "pre_pago", "valor": texto, "cupons": []}
    assert "998877" not in str(perfil)


def test_cupons_separados():
    perfil = classificar_pagamento(pre_pago(display_string="R$ 20,00", coupons=[
        {"display_amount": "R$ 15,00"}, None, {}, {"display_amount": "R$ 6,00"},
    ]))
    assert perfil["valor"] == "R$ 20,00"
    assert perfil["cupons"] == ["R$ 15,00", "R$ 6,00"]


@pytest.mark.parametrize("dados", [{}, {"display_string": "Conta 1234"}, {"display_string": "Prepaid funds"}, {"display_string": "Visa •••• 4567"}])
def test_fatura_nunca_vira_saldo(dados):
    assert classificar_pagamento(pre_pago(**dados)) == {"estado": "pre_pago", "valor": "", "cupons": []}


@pytest.mark.parametrize("tipo, texto", [(1, "•••• 1234"), (99, "Visa ending in 1234"), (None, "Cartão final 1234")])
def test_cartao(tipo, texto):
    perfil = classificar_pagamento({"is_prepay_account": False,
                                    "funding_source_details": {"type": tipo, "display_string": texto}})
    assert perfil == {"estado": "cartao", "descricao": texto}


def test_conta_ativa_sem_fonte():
    assert classificar_pagamento({"is_prepay_account": False, "account_status": 1}) == {"estado": "sem_pagamento"}


@pytest.mark.parametrize("dados", [
    {}, {"is_prepay_account": True, "balance": "12345"},
    {"is_prepay_account": False, "funding_source": "99", "account_status": 1},
    {"is_prepay_account": False, "account_status": 2},
    {"is_prepay_account": False, "funding_source_details": {"type": 8, "display_string": "PayPal"}},
    {"funding_source_details": {"type": 1}}, {"error": {"code": 190}},
])
def test_inconclusivo(dados):
    assert classificar_pagamento(dados) == {"estado": "neutro"}


@pytest.fixture
def web(monkeypatch):
    app = carregar_app()
    monkeypatch.setenv("META_ACCESS_TOKEN_7", "segredo")
    monkeypatch.setattr(app, "consultar_acesso", lambda codigo: (dict(
        id=7, nome="Teste", meta_ad_account_id="123", meta_page_id="777"), None))
    return app


@pytest.fixture
def cliente(web):
    navegador = web.app.test_client()
    with navegador.session_transaction() as sessao:
        sessao["cliente_codigo"] = "TESTE"
    return navegador


def test_rota_cache_atualizacao_e_expiracao(web, cliente):
    with patch.object(web.requests, "get") as get, patch.object(web, "registrar_meta") as log, \
            patch("pagamento.time.monotonic", return_value=10) as relogio:
        get.return_value.status_code = 200
        get.return_value.json.return_value = pre_pago(display_string="R$ 5,00")
        assert cliente.get("/api/pagamento?conta=act_999").json["valor"] == "R$ 5,00"
        args, kw = get.call_args
        assert args == (f"https://graph.facebook.com/{web.API_VERSION}/act_123",)
        assert kw["params"] == {"fields": "is_prepay_account,funding_source,funding_source_details,currency,account_status"}
        assert kw["headers"]["Authorization"] == "Bearer segredo"
        get.return_value.json.return_value = pre_pago(display_string="R$ 10,00")
        relogio.return_value = 69
        assert cliente.get("/api/pagamento").json["valor"] == "R$ 5,00"
        assert get.call_count == 1
        assert cliente.get("/api/pagamento?atualizar=1").json["valor"] == "R$ 10,00"
        assert get.call_count == 2
        relogio.return_value = 130
        cliente.get("/api/pagamento")
        assert get.call_count == 3
        log.assert_not_called()


def test_erro_timeout_e_permissao(web, cliente, caplog):
    with patch.object(web.requests, "get") as get, caplog.at_level("INFO"):
        get.side_effect = requests.Timeout("segredo")
        assert cliente.get("/api/pagamento").json == {"estado": "neutro"}
        get.side_effect = None
        get.return_value.status_code = 403
        get.return_value.json.return_value = {"error": {"code": 200, "message": "MANAGE segredo"}}
        assert cliente.get("/api/pagamento?atualizar=1").json == {"estado": "neutro"}
        for url in ("/", "/meus-anuncios"):
            pagina = cliente.get(url)
            assert pagina.status_code == 200
            assert 'id="pagamento-meta"' in pagina.text
        assert get.call_count == 2
        assert "segredo" not in caplog.text


def test_texto_malicioso_nao_vira_html(web, cliente):
    ataque = '<img src=x onerror="alert(1)"> R$ 20,00'
    with patch.object(web.requests, "get") as get:
        get.return_value.status_code = 200
        get.return_value.json.return_value = pre_pago(display_string=ataque, coupons=[dict(display_amount=ataque)])
        assert cliente.get("/api/pagamento").json == {"estado": "pre_pago", "valor": "", "cupons": []}
        get.return_value.json.return_value = dict(is_prepay_account=False,
                                                  funding_source_details=dict(type=1, display_string=ataque))
        assert cliente.get("/api/pagamento?atualizar=1").json == {"estado": "cartao", "descricao": ""}


def test_restrito_ao_cliente(web, cliente):
    with patch.object(web.requests, "get") as get:
        assert web.app.test_client().get("/api/pagamento").status_code == 401
        with cliente.session_transaction() as sessao:
            sessao["is_admin"] = True
        assert cliente.get("/api/pagamento").status_code == 403
        get.assert_not_called()


def test_cache_isolado_por_conta_cliente_e_credencial():
    cache = CachePagamento()
    for indice, chave in enumerate([(7, "act_123", "a"), (7, "act_456", "a"),
                                    (8, "act_123", "a"), (7, "act_123", "b")]):
        assert cache.consultar(*chave, False, lambda: indice) == indice


def test_sem_conta_oculta_cartao_e_nao_consulta(web, cliente, monkeypatch):
    monkeypatch.setenv("META_AD_ACCOUNT_ID_7", "")
    monkeypatch.setattr(web, "consultar_acesso", lambda codigo: (dict(
        id=7, nome="Teste", meta_ad_account_id="", meta_page_id="777"), None))
    with patch.object(web.requests, "get") as get:
        for url in ("/", "/meus-anuncios"):
            pagina = cliente.get(url)
            assert pagina.status_code == 200
            assert 'id="pagamento-meta"' not in pagina.text
        assert cliente.get("/api/pagamento").json == {"estado": "neutro"}
        get.assert_not_called()
