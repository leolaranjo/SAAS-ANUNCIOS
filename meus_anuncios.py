"""Consultas e alterações de anúncios individuais no Graph da Meta."""
from decimal import Decimal, InvalidOperation
import re

from contextlib import nullcontext
import requests
from hashlib import sha256
from datetime import datetime
import campanhas as regras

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


def consultar_anuncios(conta, token, periodo, cursor, *, banco=None):
    params = {
        "fields": ("id,account_id,name,status,effective_status,"
                   "adset{id,name,status,effective_status,start_time,created_time,end_time,"
                   "ads.limit(25){effective_status}},"
                   "campaign{id,status},"
                   f"insights.date_preset({periodo}){{account_currency,cpc,clicks,spend}}"),
        "limit": 25,
    }
    if cursor:
        params["after"] = cursor
    corpo = _meta(f"{conta}/ads", token, params=params)
    if not isinstance(corpo.get("data"), list):
        raise FalhaAnuncio("Não foi possível obter os anúncios.")
    anuncios = []
    fases = {}
    agora = datetime.now(regras.BRASILIA)
    with banco() if banco else nullcontext() as db:
        for item in corpo["data"]:
            if (not isinstance(item, dict) or str(item.get("account_id")) != conta[4:]
                    or not re.fullmatch("[0-9]{1,30}", str(item.get("id")))):
                continue
            grupo = item.get("adset") or {}
            chave = grupo.get("id")
            fim = regras.instante(grupo.get("end_time"))
            if chave not in fases:
                # Um conjunto ACTIVE com todos os vídeos em pausa ainda não está rodando.
                filhos = grupo.get("ads") or {}
                rodando = any(ad.get("effective_status") == "ACTIVE" for ad in filhos.get("data", []))
                if "data" not in filhos or (filhos.get("paging") or {}).get("next"):
                    rodando |= item.get("effective_status") == "ACTIVE"
                ativo = (grupo.get("effective_status", grupo.get("status")) == "ACTIVE"
                         and (item.get("campaign") or {}).get("status") == "ACTIVE" and rodando)
                if fim and fim <= agora:
                    fases[chave] = "Conjunto encerrado"
                elif db and chave:
                    fases[chave] = regras.acompanhar(db, conta, grupo, ativo, agora)
                else:
                    fases[chave] = regras.fase_teste(grupo, ativo, agora)
            anuncios.append(dict(grupo=grupo.get("name"), grupo_status=grupo.get("status"),
                                 campanha_status=(item.get("campaign") or {}).get("status"),
                                 fase=fases[chave], termino=regras.horario(fim) if fim else None,
                                 id=item["id"], nome=item.get("name") or "Sem nome",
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
    grupo = _meta(grupo_id, token, params={"fields": "id,account_id,campaign_id,status,start_time,created_time,end_time"})
    if (str(grupo.get("id")) != grupo_id or str(grupo.get("account_id")) != conta[4:]
            or str(grupo.get("campaign_id")) != campanha_id):
        raise FalhaAnuncio("O conjunto não corresponde à sua conta e campanha.", 403)
    campanha = _meta(campanha_id, token, params={"fields": "id,account_id,status,name,objective"})
    if str(campanha.get("id")) != campanha_id or str(campanha.get("account_id")) != conta[4:]:
        raise FalhaAnuncio("A campanha não corresponde à sua conta.", 403)
    if any(pai.get("status") not in ("ACTIVE", "PAUSED") for pai in (grupo, campanha)):
        raise FalhaAnuncio("O conjunto ou a campanha não permite ativação. Verifique na Meta.", 409)
    return grupo, campanha


class ConfirmarAtivacao(FalhaAnuncio):
    def __init__(self, mensagem, chave):
        super().__init__(mensagem, 409)
        self.chave = chave


def outros_ativos(recurso, token, ignorar):
    params = {"fields": "id,status", "limit": 100}
    vistos = set()
    ativos = set()
    while True:
        resposta = _meta(recurso, token, params=params)
        if not isinstance(resposta.get("data"), list):
            raise FalhaAnuncio("Não foi possível verificar os outros itens ativos.")
        for objeto in resposta["data"]:
            if not isinstance(objeto, dict) or not objeto.get("id") or not objeto.get("status"):
                raise FalhaAnuncio("A Meta não confirmou a situação dos outros itens.")
            if objeto["status"] == "ACTIVE" and str(objeto["id"]) != ignorar:
                ativos.add(str(objeto["id"]))
        pagina = resposta.get("paging") or {}
        if not pagina.get("next"):
            return ativos
        cursor = (pagina.get("cursors") or {}).get("after")
        if not cursor or cursor in vistos:
            raise FalhaAnuncio("A Meta não confirmou todos os itens ativos.")
        vistos.add(cursor)
        params["after"] = cursor


def confirmar_irmaos(conta, token, item, grupo, campanha, confirmacao, conjunto):
    campanha_id, grupo_id = str(campanha["id"]), str(grupo["id"])
    ignorar = "" if conjunto else str(item["id"])
    grupos = set()
    if campanha["status"] == "PAUSED":
        grupos = outros_ativos(campanha_id + "/adsets", token, grupo_id)
        anuncios = outros_ativos(campanha_id + "/ads", token, ignorar)
    elif grupo["status"] == "PAUSED":
        anuncios = outros_ativos(grupo_id + "/ads", token, ignorar)
    else:
        return
    if grupos or anuncios:
        dados = (conta, campanha_id, grupo_id, ignorar, sorted(grupos), sorted(anuncios))
        chave = sha256(repr(dados).encode()).hexdigest()
        if confirmacao != chave:
            raise ConfirmarAtivacao(
                f"Há outros itens ativos nesta estrutura ({len(grupos)} conjuntos e {len(anuncios)} anúncios). "
                "A ativação também libera a entrega dos itens ativos elegíveis e pode gerar gastos. Continuar?", chave)


def mudar_status(conta, token, anuncio, status, *, banco=None, confirmacao="", conjunto=False):
    item = _meta(anuncio, token, params={"fields": "id,account_id,adset_id,campaign_id,status"})
    if (str(item.get("id")) != anuncio or str(item.get("account_id")) != conta[4:]
            or not re.fullmatch("[0-9]+", str(item.get("adset_id")))):
        raise FalhaAnuncio("Este anúncio não pertence à sua conta.", 403)
    if item.get("status") not in ("ACTIVE", "PAUSED"):
        raise FalhaAnuncio("O status mudou. Atualize a lista para conferir.", 409)
    objetos = [("Anúncio", item)]
    grupo = None
    if status == "ACTIVE" or conjunto:
        grupo, campanha = _pais_do_anuncio(conta, token, item)
        if conjunto or campanha["status"] == "PAUSED" or grupo["status"] == "PAUSED":
            if not banco or not regras.propria(banco, conta, campanha):
                raise FalhaAnuncio("Campanha externa. Ajuste a campanha e o conjunto diretamente na Meta.", 409)
        if status == "ACTIVE":
            fim = regras.instante(grupo.get("end_time"))
            if fim and fim <= datetime.now(regras.BRASILIA):
                raise FalhaAnuncio("O conjunto terminou. Confira a programação na Meta antes de ativar.", 409)
            confirmar_irmaos(conta, token, item, grupo, campanha, confirmacao, conjunto)
            objetos = [("Campanha", campanha), ("Conjunto", grupo)] + ([] if conjunto else objetos)
        else:
            objetos = [("Conjunto", grupo)]
        if banco and (conjunto or grupo["status"] != "ACTIVE" or campanha["status"] != "ACTIVE"):
            with banco() as db:
                regras.acompanhar(db, conta, grupo, grupo["status"] == campanha["status"] == "ACTIVE")

    alterados = []
    for indice, (nome, objeto) in enumerate(objetos):
        if objeto["status"] == status:
            continue
        try:
            resultado = _meta(str(objeto["id"]), token, dados={"status": status})
            if resultado.get("success") is not True:
                raise FalhaAnuncio("A Meta não confirmou a alteração. Atualize a lista.")
        except FalhaAnuncio as erro:
            parcial = "Ativação parcial. " if alterados else ""
            anteriores = ", ".join(alterados) or "nenhum"
            pendentes = ", ".join(n for n, obj in objetos[indice+1:] if obj["status"] == "PAUSED")
            situacao = "continua em pausa" if status == "ACTIVE" and (
                erro.detalhes or "não confirmou a alteração" in str(erro)) else "sem confirmação"
            mensagem = f"{parcial}Alterações confirmadas: {anteriores}. {nome} {situacao}. "
            if pendentes:
                mensagem += f"Em pausa: {pendentes}. "
            raise FalhaAnuncio(mensagem + str(erro), erro.codigo, erro.detalhes) from erro
        alterados.append(nome)
        objeto["status"] = status
        if banco and grupo and nome in ("Campanha", "Conjunto"):
            with banco() as db:
                regras.acompanhar(db, conta, grupo, grupo["status"] == campanha["status"] == "ACTIVE")
    if status == "ACTIVE" and alterados:
        try:
            verificado, mae = _pais_do_anuncio(conta, token, item)
        except FalhaAnuncio as erro:
            raise FalhaAnuncio("Alterações aceitas: " + ", ".join(alterados) +
                               ". Não foi possível confirmar a entrega. " + str(erro),
                               erro.codigo, erro.detalhes) from erro
        pausados = [nome for nome, pai in (("Campanha", mae), ("Conjunto", verificado))
                    if pai["status"] == "PAUSED"]
        if pausados:
            raise FalhaAnuncio("A Meta ainda indica pausa em: " + ", ".join(pausados) +
                               ". Atualize para conferir a ativação.", 409)
    return dict(status=status)
