# Super Deck Recorder

Plugin Decky para gravar sessões de jogo inteiras no Steam Deck. A gravação automática vem habilitada e pode ser desativada no painel. Em **Auto Recording**, abra **Excluded Games** para pesquisar os jogos instalados da Steam e ativar a exclusão ao lado do nome. Use **Show Excluded Games Only** para revisar a seleção. Se você excluir o jogo durante uma gravação automática, o plugin encerra e salva o trecho já gravado.

## Captura

Abaixo de **Recording Folder**, use **Start Record** para iniciar uma gravação manual no Gaming Mode, inclusive na interface da Steam com todos os jogos fechados. Use **Stop Record** para encerrar e salvar. O Decky exibe um aviso **Saved** com o nome do arquivo. A gravação manual funciona com a gravação automática desligada. Se iniciada fora de um jogo, a segunda faixa grava a saída de áudio do Steam Deck. Abrir, trocar ou fechar jogos mantém a gravação manual no mesmo arquivo. Na gravação automática, fechar o jogo encerra sua gravação, e abrir outro cria um arquivo separado para o novo jogo mesmo que a Steam ainda esteja encerrando o anterior.

A captura segue a arquitetura do [BetterInstantReplay](https://github.com/TheAntVenom/BetterInstantReplay). Gamescope fornece o vídeo pelo PipeWire, GStreamer entrega os quadros ao FFmpeg e o encoder H.264 por VA-API roda no hardware AMD. A detecção inicial de jogos reaproveita o processo de lançamento observado pelo Super Deck Logs. Jogos que não passam por esse processo podem exigir suporte adicional.

Gravações manuais, gravações automáticas e clipes salvos por **Replay Clip** usam a pasta selecionada em **Recording Folder**. A pasta padrão é `~/Videos/Super Deck Recording`. Para mudar o destino das próximas gravações, abra **Recording Folder** no topo do painel. Use **Create Folder** para criar uma subpasta no diretório aberto e **Select** para confirmar o destino. Se o caminho selecionado ainda não existir, o plugin cria a pasta ao salvar.

Os nomes seguem o mesmo formato do Super Deck Logs. Exemplo: `{261225-143052} Hades (2020) {SD}.mp4`. A data e a hora são as do início da captura. Quando a Steam não informa o ano, a gravação é salva sem esse campo.

As três faixas de áudio são, em ordem:

1. Jogo e microfone, mixados. Faixa padrão.
2. Áudio do jogo.
3. Microfone selecionado como entrada padrão no SteamOS.

A segunda faixa recebe os fluxos de reprodução que o plugin consegue associar ao App ID pelo processo de áudio. O jogo continua audível pelo dispositivo de saída que estava ativo no início da gravação. Um jogo cujo servidor de áudio não expõe essa associação pode ficar sem áudio na faixa 2.

## Replay Clip na RAM

**Replay Clip** funciona mesmo com **Auto Recording** desligado. Ative o toggle **Replay Clip** para acumular fragmentos na RAM. Em **Clip Duration**, escolha 30 segundos, 1, 2, 5 ou 10 minutos, ou informe um valor de 2 a 600 segundos. O padrão é 5 minutos. A retenção também tem um limite de memória que varia de 256 MiB a 1 GiB conforme a duração escolhida. Os fragmentos mais antigos são descartados ao atingir um dos limites, então o tempo disponível pode ser menor em jogos com bitrate alto.

Use **Save Clip** para salvar direto em MP4 com a duração configurada e as três faixas. O clipe começa no keyframe no ponto de corte ou imediatamente anterior, conforme o trecho disponível, e inclui o vídeo até o próximo keyframe após o pedido. Desativar o toggle descarta os trechos que ficaram na RAM. A gravação e o modo **Replay Clip** podem ficar ativos ao mesmo tempo e compartilham o encoder da GPU. **Stop Record** encerra só o arquivo. Desligar o buffer mantém a gravação em andamento.

## Configurações avançadas

Abra **Advanced Settings**, abaixo de **Update**, para ajustar CQP, altura de saída, FPS, intervalo de keyframes, bitrate por faixa e frequência de amostragem do áudio. A resolução preserva a proporção da imagem e altera somente o vídeo gerado. Um CQP menor aumenta a qualidade e o tamanho típico dos arquivos.

Os padrões são CQP 22, resolução nativa, 60 FPS, keyframe a cada 2 segundos, AAC a 160 kbps por faixa e 48 kHz. As mudanças valem quando a próxima captura do encoder começar. Se a gravação e o Replay Clip compartilharem o encoder em uso, ambos continuam com as configurações dessa captura até ela terminar.

## Instalação e teste no Deck

Se você tem o **Super Deck Recording** instalado, desinstale essa versão pelo Decky antes de instalar o **Super Deck Recorder**. O novo plugin usa as configurações anteriores quando estão disponíveis. Use o novo link de instalação abaixo. As versões anteriores procuram o ZIP com o nome antigo.

[Baixe o ZIP estável mais recente](https://github.com/SuperSkypper/super-deck-recording/releases/latest/download/Super-Deck-Recorder.zip).

No painel **Update**, o plugin verifica o release estável mais recente e avisa quando o ZIP de uma versão nova está disponível. Use **Copy Install URL** e cole o endereço em **Decky → Settings → Developer → Install Plugin from URL**.

- Requisitos no SteamOS: Decky Loader, Gaming Mode, PipeWire com compatibilidade PulseAudio (`pw-dump` e `pactl`), GStreamer com `pipewiresrc` e `y4menc`, e FFmpeg com entrada PulseAudio, encoder `h264_vaapi` e suporte a `hybrid_fragmented` no muxer MP4. O ZIP inclui o plugin. Esses componentes precisam estar disponíveis no SteamOS.
- Confirme os elementos com `gst-inspect-1.0 pipewiresrc` e `gst-inspect-1.0 y4menc`. Confira `h264_vaapi` em `ffmpeg -encoders` e `hybrid_fragmented` em `ffmpeg -h muxer=mp4`.
- Selecione o microfone que você quer usar como entrada padrão em **Settings → Audio**. Instale o ZIP em **Decky → Settings → Developer → Install Plugin from ZIP**.
- Abra um jogo, fale no microfone e feche o jogo. Abra o MP4 e confira o vídeo e as três faixas. Adicione o jogo à lista de exclusão e abra-o novamente para confirmar que nenhuma gravação é iniciada.
- Se o painel mostrar um erro de captura, consulte `capture.log` no diretório de logs do plugin.

## Recuperação após uma falha

Durante a captura, o FFmpeg grava um `.partial.mp4` em fragmentos usando keyframes com intervalo máximo nominal de dois segundos a 60 fps. Ao encerrar normalmente, ele finaliza o MP4 e o plugin retira o sufixo `.partial`.

Se o processo cair ou faltar energia, o arquivo parcial fica na pasta de gravações. Os fragmentos já escritos podem ser recuperados. Quadros e áudio do fragmento em andamento, assim como dados ainda em cache, podem se perder. Para gerar um MP4 a partir dos fragmentos legíveis, mantendo as três faixas e sem recodificar:

```sh
ffmpeg -i "gravacao.partial.mp4" -map 0 -c copy "gravacao-recuperada.mp4"
```

## Compatibilidade

O nome atual é Super Deck Recorder. A pasta de desenvolvimento mantém o nome
antigo Super Deck Recording para compatibilidade. Use apenas Super-Deck-Recorder.zip
para instalação. Se o disco não acompanhar a captura, o vídeo finalizado com os
fragmentos disponíveis recebe o sufixo Incomplete e um aviso específico.
