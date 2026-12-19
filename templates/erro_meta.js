function mostrarErroMeta(destino, dados) {
  destino.textContent = dados.erro;
  if (!dados.detalhes) return;
  const bloco = document.createElement('details');
  const titulo = document.createElement('summary');
  titulo.textContent = 'Ver detalhes técnicos';
  const texto = document.createElement('div');
  texto.style.whiteSpace = 'pre-wrap';
  texto.style.overflowWrap = 'anywhere';
  texto.textContent = dados.detalhes;
  bloco.append(titulo, texto);
  destino.append(bloco);
}
