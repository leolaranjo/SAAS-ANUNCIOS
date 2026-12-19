import pytest

from meta_cliente import link_pagamento, traduzir_erro_meta


@pytest.mark.parametrize("conta", ["act_123", "123", " act_123 "])
def test_link_pagamento(conta):
    assert link_pagamento(conta) == "https://business.facebook.com/billing_hub/payment_settings/?asset_id=123"


@pytest.mark.parametrize("conta", ["", None, "act_"])
def test_sem_conta(conta):
    assert not link_pagamento(conta)


@pytest.mark.parametrize("mensagem,codigo,esperado", [
    ("Insufficient funds", 100, "Recarregar saldo"),
    ("Credit card declined", 100, "Recarregar saldo"),
    ("No active payment method", 100, "Recarregar saldo"),
    ("Invalid OAuth", 190, "reconectar"),
    ("Permissions error", 200, "administrador"),
    ("WhatsApp number not authorized", 200, "Vincule"),
    ("Ad account has been disabled", 100, "Qualidade da Conta"),
    ("Conta restrita", 100, "Qualidade da Conta"),
    ("Invalid image format", 100, "JPG"),
    ("Video too large", 100, "MP4"),
    ("Application request limit reached", 4, "minutos"),
])
def test_traducao(mensagem, codigo, esperado):
    assert esperado in traduzir_erro_meta(mensagem, codigo)
