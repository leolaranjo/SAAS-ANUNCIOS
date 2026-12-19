    const videos = document.getElementById('videos');
    const adicionar = document.getElementById('adicionar-video');
    const perfis = [...form.querySelectorAll('[name=poder]')];
    function validarPerfis() {
      perfis[0].setCustomValidity(perfis.some(c => c.checked) ? '' : 'Marque pelo menos uma opção de poder de compra.');
    }
    perfis.forEach(c => c.addEventListener('change', validarPerfis));
    window.addEventListener('pageshow', validarPerfis);
    validarPerfis();

    function numerar() {
      [...videos.children].forEach((bloco, i) => {
        bloco.querySelector('strong').textContent = 'Vídeo ' + (i + 1);
        bloco.querySelector('.remover').hidden = videos.children.length === 1;
      });
      adicionar.disabled = videos.children.length >= 4;
    }
    adicionar.onclick = () => {
      if (videos.children.length >= 4) return;
      const bloco = document.createElement('div');
      bloco.className = 'page-panel video-item';
      bloco.innerHTML = '<strong></strong>' +
        '<label class="field">Arquivo de vídeo<input type="file" name="criativo_arquivo" accept=".mp4,.mov" required></label>' +
        '<label class="field">Título do anúncio<input name="titulo_anuncio" required></label>' +
        '<label class="field">Texto principal<textarea name="texto_principal" rows="3" required></textarea></label>' +
        '<button type="button" class="exemplo remover">Remover vídeo</button>';
      videos.append(bloco);
      numerar();
      bloco.querySelector('input').focus();
    };
    videos.onclick = event => {
      if (!event.target.matches('.remover') || videos.children.length === 1) return;
      let bloco = event.target.closest('.video-item');
      if (bloco === videos.firstElementChild) {
        bloco = bloco.nextElementSibling;
        creativeFile.files = bloco.querySelector('input[type=file]').files;
        videoCover.value = '';
        for (const nome of ['titulo_anuncio','texto_principal']) {
          document.getElementById(nome).value = bloco.querySelector('[name=' + nome + ']').value;
        }
        updateMediaPreview();
      }
      bloco.remove();
      numerar();
    };

    const andamento = document.getElementById('andamento');
    const verificacao = document.getElementById('verificacao');
    const confirmacaoVerba = document.getElementById('confirmacao-verba');
    const resumoEnvio = () => {
      const campos = new URLSearchParams();
      for (const [key,value] of new FormData(form)) {
        if (!(value instanceof File) && key !== 'confirmacao_verba') campos.append(key,value);
      }
      return campos;
    };
    form.addEventListener('submit', async event => {
      event.preventDefault();
      if (submit.disabled) return;
      confirmacaoVerba.value = '';
      verificacao.hidden = true;
      andamento.hidden = false;
      andamento.textContent = 'Conferindo campanha, localização e orçamento na Meta…';
      submit.disabled = true;
      let enviando = false;
      try {
        const arquivos = [...videos.querySelectorAll('[name=criativo_arquivo]')].map(input => input.files[0]);
        if (!arquivos.length || arquivos.length > 4 || arquivos.some(f => !f?.size || !videoExtension.test(f.name))) {
          throw Error('Selecione de 1 a 4 vídeos MP4 ou MOV válidos.');
        }
        if (arquivos.reduce((n,f) => n+f.size, videoCover.files[0]?.size || 0) >= 100*1024*1024) {
          throw Error('O lote completo deve ter menos de 100 MB.');
        }
        const body = resumoEnvio();
        let resumo = '';
        {% if g.cliente %}
        const resposta = await fetch({{ url_for('pre_checagem')|tojson }}, {method:'POST', body});
        const plano = await resposta.json();
        if (!resposta.ok) {
          verificacao.hidden = false;
          mostrarErroMeta(verificacao, plano);
          return;
        }
        const atuais = [...videos.querySelectorAll('[name=criativo_arquivo]')];
        if (body.toString() !== resumoEnvio().toString() || arquivos.some((f,i) => atuais[i]?.files[0] !== f)) {
          throw Error('Os dados mudaram. Clique novamente para conferir.');
        }
        const situacao = status => status === 'PAUSED' ? 'em pausa' : status === 'ACTIVE' ? 'em atividade' : 'novo';
        resumo = plano.nome + '\nCampanha: ' + (plano.campanha ? situacao(plano.campanha) : 'nova') +
          ' · Conjunto: ' + situacao(plano.conjunto) + '\n';
        if (plano.campanha === 'PAUSED' || plano.conjunto === 'PAUSED') {
          resumo += 'A entrega ficará bloqueada até a ativação em Meus Anúncios.\n';
        }
        if (plano.alteracao) {
          resumo += 'Você está alterando o orçamento diário ' + (plano.nivel === 'campanha' ? 'da campanha' : 'do conjunto') +
            ' de ' + money.format(plano.atual/100) + '/dia para ' + money.format(plano.novo/100) + '/dia. ' +
            (plano.nivel === 'campanha' ? 'A mudança vale para todos os conjuntos dessa campanha.' : 'A mudança vale para todos os anúncios desse conjunto.') +
            ' Mesmo com vídeos pausados, a nova verba se aplica aos anúncios ativos.\n';
          if (plano.grande) resumo += 'Saltos grandes de verba podem fazer a Meta recalibrar a entrega.\n';
        } else {
          resumo += !plano.atual && plano.conjunto ? 'A Meta não informou a verba atual. Ela será mantida.\n' :
            'Orçamento diário: ' + money.format(plano.novo/100) + ' por ' + plano.nivel + '.\n';
        }
        resumo += plano.conjunto ? 'Será mantida a programação do conjunto.\n' : datePreview.textContent + '\n';
        {% endif %}
        const ativo = publicationStatus.value === 'ACTIVE';
        if (!window.confirm(resumo + '\nConfirmar envio de ' + arquivos.length + ' vídeo(s) ' +
          (ativo ? 'com publicação ativa? A entrega pode gerar gastos.' : 'em pausa?'))) return;
        {% if g.cliente %}
        confirmacaoVerba.value = plano.confirmacao || '';
        {% endif %}
        if (!form.reportValidity()) return;
        andamento.textContent = 'Enviando os vídeos em sequência. Não feche esta página.';
        submitLabel.textContent = 'Criando anúncios…';
        form.setAttribute('aria-busy','true');
        HTMLFormElement.prototype.submit.call(form);
        enviando = true;
      } catch (erro) {
        verificacao.hidden = false;
        verificacao.textContent = erro instanceof TypeError ? 'Falha ao consultar a Meta. Tente novamente.' : erro.message;
      } finally {
        if (!enviando) {
          submit.disabled = false;
          andamento.hidden = true;
        }
      }
    });
