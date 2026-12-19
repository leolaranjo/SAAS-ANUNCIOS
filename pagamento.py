"""Leitura informativa da forma de pagamento, sem usar a fatura como crédito."""
from collections import OrderedDict
from hashlib import sha256
import re
from threading import Lock
import time

CAMPOS = "is_prepay_account,funding_source,funding_source_details,currency,account_status"
CARTAO = re.compile(r"\b(?:cartão|cartao|card|visa|mastercard|master card|amex|american express|elo|hipercard)\b", re.I)
VALOR = re.compile(
    r"(?:[$€£¥₹]|\b(?:BRL|USD|EUR|GBP))\s*[\d.,]+|\d[\d.,]*\s*(?:[$€£¥₹]|\b(?:BRL|USD|EUR|GBP)\b)"
    r"|\b\d+[.,]\d{2}\b|^[\d., ]+$", re.I,
)
NUMERO_CARTAO = re.compile(r"(?<!\d)(?:\d[ -]?){12,19}(?!\d)")


def texto_exibivel(valor):
    if not isinstance(valor, str) or len(valor) > 300 or "<" in valor or ">" in valor:
        return ""
    return " ".join(valor.split())


def classificar_pagamento(dados):
    neutro = {"estado": "neutro"}
    if not isinstance(dados, dict) or "error" in dados:
        return neutro
    pre = dados.get("is_prepay_account")
    detalhes = dados.get("funding_source_details")
    if detalhes is None:
        # Uma fonte existente sem detalhes pode indicar falta da permissão MANAGE.
        if (pre is False and str(dados.get("account_status")) == "1"
                and dados.get("funding_source") in (None, "", 0, "0")):
            return {"estado": "sem_pagamento"}
        return neutro
    if not isinstance(detalhes, dict):
        return neutro

    texto = texto_exibivel(detalhes.get("display_string"))
    if pre is True:
        # Preserve a moeda e os separadores locais. Nunca derive saldo de outros campos.
        if (not VALOR.search(texto) or not any(c.isdigit() for c in texto) or CARTAO.search(texto)
                or NUMERO_CARTAO.search(texto) or re.search(r"[*•]{2,}", texto)):
            texto = ""
        cupons = detalhes.get("coupons")
        valores = []
        if isinstance(cupons, list):
            for cupom in cupons:
                if isinstance(cupom, dict):
                    valor = texto_exibivel(cupom.get("display_amount"))
                    if valor:
                        valores.append(valor)
        return {"estado": "pre_pago", "valor": texto, "cupons": valores}

    tipo = detalhes.get("type")
    if pre is False and (str(tipo) == "1" or CARTAO.search(texto)):
        # Só mostre os últimos quatro dígitos mesmo se o provedor enviar mais.
        if sum(c.isdigit() for c in texto) > 4:
            texto = ""
        return {"estado": "cartao", "descricao": texto}
    return neutro


class CachePagamento:
    """Cache por processo, isolado por cliente, conta e credencial."""

    def __init__(self):
        self.itens = OrderedDict()
        self.lock = Lock()

    def consultar(self, cliente, conta, token, atualizar, buscar):
        chave = (cliente, conta, sha256(token.encode()).digest())
        inicio = time.monotonic()
        with self.lock:
            _, expira, dados = self.itens.get(chave, (0, 0, None))
            if not atualizar and inicio < expira:
                return dados
        # Não bloqueie outras contas enquanto a Meta responde.
        dados = buscar()
        with self.lock:
            # Uma consulta anterior lenta não deve sobrescrever uma atualização manual.
            anterior = self.itens.get(chave)
            if anterior and anterior[0] > inicio:
                return anterior[2]
            self.itens[chave] = (inicio, time.monotonic() + 60, dados)
            self.itens.move_to_end(chave)
            if len(self.itens) > 512:
                self.itens.popitem(last=False)
        return dados
