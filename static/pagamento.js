(() => {
  const painel = document.getElementById('pagamento-meta');
  const botao = document.getElementById('atualizar-pagamento');
  const titulo = document.getElementById('titulo-pagamento');
  const valor = document.getElementById('valor-meta');
  const aviso = document.getElementById('aviso-pagamento');
  const cupons = document.getElementById('cupons-meta');
  const tituloPadrao = titulo.textContent;
  const avisoPadrao = aviso.textContent;

  function mostrar(dados) {
    titulo.textContent = tituloPadrao;
    aviso.textContent = avisoPadrao;
    valor.textContent = '';
    cupons.hidden = true;
    cupons.textContent = '';
    if (dados.estado === 'pre_pago') {
      if (dados.valor) {
        titulo.textContent = 'Saldo pré-pago disponível na Meta:';
        valor.textContent = dados.valor;
        aviso.textContent = 'Seus anúncios consomem este saldo. Se o saldo acabar antes do fim da campanha, a Meta pausa a veiculação até você recarregar (ou usa um cartão reserva, caso tenha cadastrado na sua conta).';
      } else {
        titulo.textContent = 'Sua conta opera com saldo pré-pago na Meta.';
        aviso.textContent = 'Não foi possível ler o valor exato agora — confira na central oficial antes de ativar sua campanha.';
      }
      if (dados.cupons?.length) {
        cupons.textContent = 'Cupons da Meta: ' + dados.cupons.join(' · ');
        cupons.hidden = false;
      }
    } else if (dados.estado === 'cartao') {
      titulo.textContent = 'Pagamento configurado na Meta: Cartão de crédito cadastrado';
      valor.textContent = dados.descricao || '';
      aviso.textContent = 'Você não precisa recarregar saldo pré-pago — a Meta cobra o investimento diretamente no cartão cadastrado na sua conta conforme o anúncio roda.';
    } else if (dados.estado === 'sem_pagamento') {
      titulo.textContent = 'Nenhuma forma de pagamento ativa foi encontrada nesta conta.';
      aviso.textContent = 'Clique em “Recarregar saldo (Pix / Cartão)” para cadastrar Pix ou Cartão na Meta.';
    }
  }

  async function consultar(forcar) {
    botao.disabled = true;
    botao.textContent = 'Atualizando…';
    const controle = new AbortController();
    const limite = setTimeout(() => controle.abort(), 10000);
    try {
      const resposta = await fetch(painel.dataset.url + (forcar ? '?atualizar=1' : ''), {
        cache: 'no-store', signal: controle.signal
      });
      mostrar(resposta.ok ? await resposta.json() : {});
    } catch {
      mostrar({});
    } finally {
      clearTimeout(limite);
      botao.textContent = 'Atualizar';
      botao.disabled = false;
    }
  }
  botao.addEventListener('click', () => consultar(true));
  consultar(false);
})();
