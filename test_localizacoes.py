import json
from unittest.mock import patch

import pytest

from localizacoes import areas_iguais, assinador_local, identidade, montar_geo_locations
from test_publicacao import carregar_app


ASSINADOR = assinador_local("teste", 7, "act_123")
BR = dict(type="country", key="BR")
PINO = dict(type="custom", latitude=-23.55, longitude=-46.63, radius=5)
CIDADE = dict(type="city", key="123", name="Maceió", region="Alagoas", country_code="BR")


def local(tipo, chave, **extras):
    item = dict(CIDADE, type=tipo, key=chave, **extras)
    item["assinatura"] = ASSINADOR.get_signature(identidade(item)).decode()
    return item


def montar(*locais):
    return montar_geo_locations(list(locais), ASSINADOR)[0]


@pytest.fixture
def web(monkeypatch):
    modulo = carregar_app()
    monkeypatch.setenv("META_ACCESS_TOKEN_7", "segredo")
    monkeypatch.setattr(modulo, "consultar_acesso", lambda codigo: (dict(
        id=7, nome="Teste", meta_ad_account_id="123"), None))
    return modulo


@pytest.fixture
def cliente(web):
    navegador = web.app.test_client()
    with navegador.session_transaction() as sessao:
        sessao["cliente_codigo"] = "TESTE"
    return navegador


def test_busca_autenticada(web, cliente):
    with patch.object(web.requests, "get") as get, patch.object(web, "registrar_meta"):
        get.return_value.status_code = 200
        get.return_value.json.return_value = {"data": [
            dict(CIDADE, latitude="-9.66", longitude=-35.73, interno="oculto"),
            dict(CIDADE, key="2", type="region", name="Alagoas"),
            dict(CIDADE, country_code="US"), dict(CIDADE, type="zip"), None,
        ]}
        resposta = cliente.get("/api/localizacoes?q=Alagoas")
        assert resposta.status_code == 200
        args, kw = get.call_args
        assert args[0].endswith(f"/{web.API_VERSION}/search")
        assert kw["headers"]["Authorization"] == "Bearer segredo"
        params = kw["params"]
        assert params["type"] == "adgeolocation" and params["q"] == "Alagoas"
        assert params["country_code"] == "BR"
        assert json.loads(params["location_types"]) == ["city", "region"]
        cidade, estado = resposta.get_json()
        assert cidade["latitude"] == -9.66 and "interno" not in cidade
        assert "latitude" not in estado and "longitude" not in estado
        geo, _ = montar_geo_locations([dict(cidade, radius=25), estado],
                                      assinador_local(web.app.secret_key, 7, "act_123"))
        assert geo["regions"] == [{"key": "2"}]
        assert geo["cities"][0]["key"] == "123"


def test_busca_privada(web, cliente):
    with patch.object(web, "consultar_objeto_meta") as consulta:
        assert web.app.test_client().get("/api/localizacoes?q=Rio").status_code == 401
        assert cliente.get("/api/localizacoes?q=a").status_code == 400
        with cliente.session_transaction() as sessao:
            sessao["is_admin"] = True
        assert cliente.get("/api/localizacoes?q=Rio").status_code == 403
        consulta.assert_not_called()


def test_erro_busca(web, cliente):
    erro = web.ErroMeta("access token segredo", codigo=190, http_status=400)
    with patch.object(web, "consultar_objeto_meta", side_effect=erro):
        resposta = cliente.get("/api/localizacoes?q=Rio")
        assert resposta.status_code == 502
        assert "reconectar" in resposta.json["erro"]
        assert "segredo" not in resposta.text and "[oculto]" in resposta.json["detalhes"]


def test_pais_estados():
    assert montar(BR) == montar(BR, BR) == {"countries": ["BR"]}
    a, b = local("region", "1"), local("region", "2")
    assert montar(a, b, a) == {"regions": [{"key": "1"}, {"key": "2"}]}


def test_mista_e_reuso():
    a, b = local("city", "1", radius=17), local("city", "2", radius=80)
    estado = local("region", "3")
    geo = montar(a, b, estado, PINO, PINO, b)
    assert geo == {
        "cities": [{"key": "1", "radius": 17, "distance_unit": "kilometer"},
                   {"key": "2", "radius": 80, "distance_unit": "kilometer"}],
        "regions": [{"key": "3"}],
        "custom_locations": [{"latitude": -23.55, "longitude": -46.63,
                              "radius": 5, "distance_unit": "kilometer"}],
    }
    assert areas_iguais(geo, montar(PINO, estado, b, a))
    assert not areas_iguais(geo, montar(PINO, estado, a))
    assert not areas_iguais(geo, montar(PINO, estado, b, dict(a, radius=18)))
    assert not areas_iguais(geo, montar(dict(PINO, radius=7), estado, b, a))


@pytest.mark.parametrize("raio", [1, 80])
def test_pinos(raio):
    assert len(montar(dict(PINO, radius=raio), dict(PINO, latitude=-22.9068, longitude=-43.1729))
               ["custom_locations"]) == 2


@pytest.mark.parametrize("itens", [
    [], [BR, PINO], [{"type": "country", "key": "US"}], [CIDADE],
    [local("region", "1", radius=18)], [local("city", "1", radius=16)],
    [local("city", "1", radius=81)], [local("city", "1", radius=17.5)],
    [dict(PINO, radius=True)], [dict(PINO, radius=0)], [dict(PINO, radius=81)],
    [dict(PINO, latitude=91)], [dict(PINO, longitude=181)], [dict(PINO, latitude=float("nan"))],
    [dict(PINO, latitude=-34.6, longitude=-58.38)], [PINO, dict(PINO, radius=6)],
    [dict(local("city", "1", radius=25), key="2")], [None],
])
def test_rejeita_invalidos(itens):
    with pytest.raises(ValueError):
        montar(*itens)


def test_coordenadas_inteiras_no_navegador():
    cidade = local("city", "10", latitude=-23.0, longitude=-45.0, radius=25)
    assert montar(cidade) == montar(dict(cidade, latitude=-23, longitude=-45))
