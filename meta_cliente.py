"""Orientações para clientes do Filareto Ads."""
import re
import unicodedata


def link_pagamento(conta):
    numero = re.sub("[^0-9]", "", str(conta or ""))
    if numero:
        return f"https://business.facebook.com/billing_hub/payment_settings/?asset_id={numero}"
    return ""


def traduzir_erro_meta(mensagem, codigo=None, subcodigo=None, http_status=None):
    texto = unicodedata.normalize("NFKD", mensagem.lower()).encode("ascii", "ignore").decode()
    codigo = str(codigo)
    if http_status == 429 or codigo in {"4", "17", "32", "613", "80000", "80004"} or re.search(
        "rate limit|request limit|too many requests|limite de requisicoes", texto
    ):
        return "A Meta limitou as solicitações temporariamente. Aguarde alguns minutos e tente novamente."
    if codigo in {"102", "190"} or http_status == 401 or "access token" in texto:
        return "A conexão com a Meta expirou ou é inválida. Peça ao suporte para reconectar sua conta."
    if str(subcodigo) == "1487390" or re.search(
        "payment|billing|credit card|card declined|funding source|insufficient (funds|balance)|"
        "outstanding balance|pagamento|cartao|saldo|cobranca", texto
    ):
        return ("Confira o saldo e a forma de pagamento na Meta. Use Recarregar saldo (Pix / Cartão) "
                "para adicionar fundos ou atualizar o cartão e tente novamente.")
    if re.search("account.{0,50}(disabled|restricted|deactivated|suspended)|conta.{0,50}(restrita|desativada|suspensa)", texto):
        return "A Meta restringiu ou desativou a conta de anúncios. Confira o motivo na Qualidade da Conta e solicite uma análise."
    if re.search("whats ?app|whatsapp_number", texto):
        return "Vincule o número do WhatsApp à Página do Facebook e autorize seu uso em anúncios nas configurações da Página."
    if codigo in {"10", "200", "294"} or http_status == 403 or re.search("permission|permiss|access denied", texto):
        return "Sem permissão na Meta. Peça ao administrador acesso à conta de anúncios e à Página do Facebook para gerenciar anúncios."
    if re.search("budget|orcamento|minimum spend", texto):
        return "A Meta recusou o orçamento. Confira o valor mínimo diário na Meta e ajuste a verba."
    if http_status == 413 or re.search("image|video|media file|file size|file too large|imagem|arquivo|formato", texto):
        return "Confira o formato e o tamanho da imagem ou do vídeo. Tente uma imagem JPG ou PNG ou um vídeo MP4 menor."
    return "A Meta não concluiu a solicitação. Confira os dados e envie os detalhes técnicos ao suporte se o erro persistir."


def detalhes_graph(erro, status):
    campos = ("message", "error_user_title", "error_user_msg", "code", "error_subcode")
    itens = [f"error.{campo}: {erro[campo]}" for campo in campos if erro.get(campo) is not None]
    return "\n".join([f"HTTP {status}", *itens])
