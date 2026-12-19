"""Consultas e alterações de anúncios individuais no Graph da Meta."""
from decimal import Decimal, InvalidOperation
import re

import requests

from meta_cliente import detalhes_graph, traduzir_erro_meta


class FalhaAnuncio(Exception):
    def __init__(self, mensagem, codigo=502, detalhes=""):
        super().__init__(mensagem)
        self.codigo = codigo
        self.detalhes = detalhes


def _meta(recurso, token, *, params=None, dados=None):
    try:
        resposta = requests.request(
            "GET" if dados is None else "POST",
            f"https://graph.facebook.com/v24.0/{recurso}",
            headers={"Authorization": f"Bearer {token}"},
            params=params, data=dados, timeout=(3, 8), allow_redirects=False,
        )
        corpo = resposta.json()
    except (requests.RequestException, ValueError):
        raise FalhaAnuncio("Sem resposta da Meta. Atualize a lista antes de tentar novamente.") from None
    if not isinstance(corpo, dict):
        raise FalhaAnuncio("Resposta inesperada da Meta.")
    if not resposta.ok or "error" in corpo:
        erro = corpo["error"] if isinstance(corpo.get("error"), dict) else {}
        codigo = erro.get("code")
        detalhes = detalhes_graph(erro, resposta.status_code)
        mensagem = traduzir_erro_meta(detalhes, codigo, erro.get("error_subcode"), resposta.status_code)
        proibido = codigo in (10, 200, 294) or resposta.status_code == 403
        raise FalhaAnuncio(mensagem, 403 if proibido else 502, detalhes)
    return corpo


def _metricas(anuncio):
    try:
        linha = anuncio["insights"]["data"][0]
        moeda = linha["account_currency"]
        cliques = int(linha.get("clicks", 0))
        gasto = Decimal(linha["spend"])
        if cliques < 0 or not gasto.is_finite() or not re.fullmatch("[A-Z]{3}", moeda):
            return None
        cpc = None
        if cliques:
            cpc = Decimal(linha["cpc"]) if linha.get("cpc") else gasto / cliques
            if not cpc.is_finite():
                return None
        return dict(moeda=moeda, cliques=cliques, gasto=str(gasto),
                    cpc=str(cpc) if cpc is not None else None)
    except (KeyError, IndexError, ValueError, InvalidOperation, TypeError):
        return None


def consultar_anuncios(conta, token, periodo, cursor):
    params = {
        "fields": ("id,account_id,name,status,effective_status,"
                   f"insights.date_preset({periodo}){{account_currency,cpc,clicks,spend}}"),
        "limit": 25,
    }
    if cursor:
        params["after"] = cursor
    corpo = _meta(f"{conta}/ads", token, params=params)
    if not isinstance(corpo.get("data"), list):
        raise FalhaAnuncio("Não foi possível obter os anúncios.")
    anuncios = []
    for item in corpo["data"]:
        if (not isinstance(item, dict) or str(item.get("account_id")) != conta[4:]
                or not re.fullmatch("[0-9]{1,30}", str(item.get("id")))):
            continue
        anuncios.append(dict(id=item["id"], nome=item.get("name") or "Sem nome",
                             status=item.get("status"), entrega=item.get("effective_status"),
                             metricas=_metricas(item)))
    # Nunca repassar a URL de paginação da Meta, que pode incluir credenciais.
    pagina = corpo.get("paging") or {}
    proximo = pagina.get("cursors", {}).get("after") if pagina.get("next") else None
    return dict(anuncios=anuncios, cursor=proximo)


def _pais_do_anuncio(conta, token, item):
    grupo_id = str(item["adset_id"])
    campanha_id = str(item.get("campaign_id"))
    if not re.fullmatch("[0-9]+", campanha_id):
        raise FalhaAnuncio("Não foi possível confirmar a campanha deste anúncio.", 409)
    grupo = _meta(grupo_id, token, params={"fields": "id,account_id,campaign_id,status"})
    if (str(grupo.get("id")) != grupo_id or str(grupo.get("account_id")) != conta[4:]
            or str(grupo.get("campaign_id")) != campanha_id):
        raise FalhaAnuncio("O conjunto não corresponde à sua conta e campanha.", 403)
    campanha = _meta(campanha_id, token, params={"fields": "id,account_id,status"})
    if str(campanha.get("id")) != campanha_id or str(campanha.get("account_id")) != conta[4:]:
        raise FalhaAnuncio("A campanha não corresponde à sua conta.", 403)
    if any(pai.get("status") not in ("ACTIVE", "PAUSED") for pai in (grupo, campanha)):
        raise FalhaAnuncio("O conjunto ou a campanha não permite ativação. Verifique na Meta.", 409)
    return grupo, campanha


def mudar_status(conta, token, anuncio, status):
    # O token global pode acessar várias contas. A lista enviada ao navegador
    # não é prova de propriedade. adset_id distingue anúncio de campanha/conjunto.
    item = _meta(anuncio, token, params={"fields": "id,account_id,adset_id,campaign_id,status"})
    if (str(item.get("id")) != anuncio or str(item.get("account_id")) != conta[4:]
            or not re.fullmatch("[0-9]+", str(item.get("adset_id")))):
        raise FalhaAnuncio("Este anúncio não pertence à sua conta.", 403)
    if item.get("status") not in ("ACTIVE", "PAUSED"):
        raise FalhaAnuncio("O status mudou. Atualize a lista para conferir.", 409)
    # Valide toda a hierarquia antes do primeiro POST. Libere a campanha por
    # último para não reativar outros anúncios se a atualização inicial falhar.
    objetos = [item]
    if status == "ACTIVE":
        objetos.extend(_pais_do_anuncio(conta, token, item))
    alterados = 0
    for objeto in objetos:
        if objeto["status"] == status:
            continue
        try:
            resultado = _meta(str(objeto["id"]), token, dados={"status": status})
            if resultado.get("success") is not True:
                raise FalhaAnuncio("A Meta não confirmou a alteração. Atualize a lista.")
        except FalhaAnuncio as erro:
            if alterados:
                raise FalhaAnuncio(f"Ativação parcial. Atualize a lista e confira a entrega. {erro}",
                                   erro.codigo, erro.detalhes) from erro
            raise
        alterados += 1
    return dict(status=status)
