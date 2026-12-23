# EdX Autograder

Corretor de exercícios Python integrado ao EdX por LTI 1.1. O EdX faz um POST assinado para abrir o formulário em um iframe. O aluno envia código ou um arquivo Python; o servidor executa os testes Pytest em um container isolado, salva o resultado e transmite a nota da última avaliação ao EdX pelo Basic Outcomes Service, mesmo quando ela diminui.

São 32 exercícios da USP, definidos em `courses/usp/exercises/*.toml`. O corretor gera os testes Pytest em memória e os executa no sandbox. Cada exercício escolhe casos com pesos individuais ou grupos “tudo ou nada”. Os casos atuais da USP preservam as baterias e pesos anteriores. A nota interna vai de 0 a 10; o retorno LTI usa 0 a 1. PostgreSQL é obrigatório em produção, desenvolvimento e testes.

## Requisitos

- Docker Engine ou Docker Desktop em execução.
- Docker Compose v2.28 ou superior, disponível como `docker compose` (não `docker-compose` v1).
- Para executar diretamente no host: Python 3.13+ e `make`.
- Para produção com Compose, Python e PostgreSQL são instalados nas imagens; não é necessário um ambiente virtual no servidor.

Python 3.13 e Django 6.0.4 já eram usados antes da migração Pytest/PostgreSQL. O projeto não atualiza o Python do sistema nem depende dele no modo Compose. A imagem usa Debian Bookworm explicitamente para não acompanhar silenciosamente mudanças de distribuição. Não é possível garantir compatibilidade com qualquer Linux antigo: o kernel e o Docker da USP precisam suportar essas imagens e os limites de recursos usados pelo corretor.

O wrapper verifica os recursos necessários do Compose antes de iniciar a instalação. A descoberta segura das variáveis usa `config --environment`, disponível a partir da série 2.28; se o plugin for antigo, atualize somente esse plugin com o administrador, sem substituir o Python da distribuição. A interpretação do `.env` é feita pelo Compose, não executada como script shell.

## Instalação em produção na USP

Crie manualmente o arquivo `.env`, usando `.env.example` como referência. O projeto não gera esse arquivo automaticamente e falha se ele estiver ausente.

Restrinja a leitura desse arquivo ao usuário do serviço, por exemplo com `chmod 600 .env`.

Preencha pelo menos:

| Variável | Valor |
| --- | --- |
| `DJANGO_SECRET_KEY` | Chave aleatória, exclusiva da instalação |
| `DJANGO_DEBUG` | `False` |
| `DJANGO_ALLOWED_HOSTS` | IP/domínio acessado pelo EdX, sem protocolo nem porta, separado por vírgulas |
| `POSTGRES_DB`, `POSTGRES_USER`, `POSTGRES_PASSWORD` | Banco, usuário e senha reais |
| `LTI_PASSPORTS` | Credenciais combinadas com o EdX |

Para gerar uma chave Django, por exemplo:

```bash
python3 -c "import secrets; print(secrets.token_hex(50))"
```

O passaporte aceita três formatos:

```dotenv
# Um par:
LTI_PASSPORTS=chave:segredo

# Formato do EdX, incluindo o identificador:
LTI_PASSPORTS=corretor-usp:chave:segredo

# Várias integrações, sem ambiguidade quando o segredo contém dois-pontos:
LTI_PASSPORTS='{"chave1":"segredo1","chave2":"segredo:com:dois-pontos"}'
```

Também é possível usar apenas `LTI_CONSUMER_KEY` e `LTI_SHARED_SECRET`. As credenciais de desenvolvimento não são aceitas como padrão em produção. `.env` é ignorado pelo Git e não entra na imagem Docker.

Depois de configurar:

```bash
make prod-init
```

O comando constrói a imagem, inicia o PostgreSQL, valida o catálogo TOML, aplica as migrações, coleta os arquivos estáticos e inicia o Gunicorn. Aguarda banco e web ficarem saudáveis e executa uma correção de diagnóstico real em Docker. Uma falha nessas etapas interrompe o comando com erro.

Execute com o usuário normal do serviço, **sem `sudo make`**. O Make usa `tools/compose.sh` para descobrir UID/GID, acrescentar apenas o grupo necessário para acessar o socket e criar a pasta temporária antes de montá-la. O processo web e os avaliadores não rodam como root; a instalação de pacotes como root ocorre somente durante a construção da imagem. O PostgreSQL oficial administra as permissões do próprio volume.

Se uma instalação antiga deixou `/tmp/autograder` pertencendo ao root, escolha um novo diretório exclusivo e gravável em `AUTOGRADER_TMP_DIR_HOST`, em vez de tornar pastas públicas graváveis ou executar todo o projeto como root. Não altere dono/permissões de arquivos antigos sem conferir se contêm dados ou se há avaliações em andamento.

Comandos úteis:

```bash
make prod-status
make prod-logs
make doctor
make prod-stop
```

O serviço web escuta na porta 8000, alterável por `AUTOGRADER_WEB_PORT`. O PostgreSQL persiste no volume `postgres_data`; sua porta publicada é acessível apenas por 127.0.0.1, e pode ser alterada com `POSTGRES_PORT_HOST`. `make prod-stop` preserva os dados.

No Compose, a conexão interna usa `POSTGRES_HOST=db` e porta 5432. `DATABASE_URL`, quando definida, tem prioridade: para usar o banco do próprio Compose, o hostname dessa URL também precisa ser `db`. Diretamente no host, use localhost e a porta publicada.

Para usar outro arquivo de ambiente:

```bash
make prod-init ENV_FILE=/caminho/configuracao.env
```

O servidor precisa de acesso ao socket do Docker para criar os containers de correção. O Compose já monta o socket e o diretório compartilhado. Se o Django rodar diretamente no Linux, o usuário do serviço precisa ter permissão para usar o Docker.

Essa autorização deve ser feita uma vez pelo administrador da infraestrutura. Acesso ao grupo/socket Docker concede poderes equivalentes a root no host, mesmo com um processo web sem privilégios; não use `chmod 666` no socket. O fluxo fornecido presume um daemon Docker local, sem remapeamento de usuários. Docker remoto/rootless/user namespaces precisam de adaptação dos caminhos e UIDs pela infraestrutura.

Para comandos Compose adicionais, prefira o mesmo wrapper, que também respeita `ENV_FILE`:

```bash
ENV_FILE=/caminho/configuracao.env sh tools/compose.sh ps
```

Se chamar `docker compose` diretamente, configure manualmente `AUTOGRADER_ENV_FILE`, `AUTOGRADER_WEB_UID`, `AUTOGRADER_WEB_GID` e `AUTOGRADER_DOCKER_GID` e prepare a pasta compartilhada. Os comandos de manutenção documentados usam o wrapper para evitar essa diferença.

### HTTPS e proxy reverso

O navegador do aluno precisa alcançar o autograder. Se o EdX usa HTTPS, o iframe também precisa usar HTTPS. Configure TLS no proxy da infraestrutura, encaminhando para o serviço web na porta 8000.

O proxy deve preservar o caminho e a query string, e informar corretamente `Host` (ou `X-Forwarded-Host`) e `X-Forwarded-Proto`. A assinatura OAuth depende da URL externa exata, incluindo protocolo e porta. Cabeçalhos encaminhados devem ser definidos pelo proxy confiável.

O timeout do proxy deve comportar a correção síncrona e o callback (o Gunicorn usa 90 segundos). Não há fila assíncrona: dimensionamento para uma turma inteira submetendo ao mesmo tempo precisa ser validado à parte.

Não permita acesso público que contorne esse proxy confiável; restrinja a porta web por firewall/rede conforme a infraestrutura. O proxy não deve acrescentar `X-Frame-Options: DENY/SAMEORIGIN` nem uma política `frame-ancestors` que bloqueie o domínio EdX. Para código de até 256 KiB, configure também um limite de upload no proxy que comporte o formulário completo.

O callback sai do servidor para o endereço `lis_outcome_service_url` fornecido pelo launch assinado. Libere DNS e saída HTTPS para o LMS. A verificação TLS permanece ativa; CA institucional e proxy podem ser configurados por `REQUESTS_CA_BUNDLE`, `HTTPS_PROXY` e `NO_PROXY`. Se necessário, monte o arquivo da CA somente para leitura no serviço web. Não resolva erros de certificado desligando a verificação TLS.

O endpoint de LTI permite iframe e dispensa cookies de terceiros: a sessão do formulário usa um token assinado com validade de uma hora. Ao expirar, o aluno deve reabrir o exercício no EdX.

Launches exigem timestamp/nonce OAuth e não podem ser repetidos. O banco compartilha essa proteção entre workers e descarta nonces expirados; a tolerância é de 90 minutos, conforme o guia LTI 1.1. Mantenha os relógios do LMS e do servidor sincronizados. O token do formulário não reutiliza o nonce do launch para as submissões seguintes.

### Configuração no EdX Studio

No curso, cadastre o passaporte no formato:

```text
corretor-usp:chave:segredo
```

No componente LTI, use o ID `corretor-usp`, habilite **Accept Grades** e configure a URL:

```text
https://DOMINIO-OU-IP/lti/avaliacao/?exercise=week_4_fatorial
```

O launch precisa fornecer `user_id` e, para retorno da nota, `lis_outcome_service_url` e `lis_result_sourcedid`. O identificador de resultado é tratado como opaco e preservado no XML.

Dependendo da versão do EdX Studio, a opção de notas pode aparecer como **This activity is graded / Graded**, em vez de **Accept Grades**. A unidade precisa estar em uma subseção avaliada para a nota contar no curso; confira também a aceitação de notas depois do prazo. Consulte a [documentação oficial do Open edX](https://docs.openedx.org/en/latest/educators/how-tos/course_development/exercise_tools/set_up_lti_1_1_component.html).

As rotas antigas `/lti/introcomp2024/<exercicio>` continuam disponíveis com e sem barra final. Por exemplo, `/lti/introcomp2024/paridade`. Não é necessário trocar essas URLs para usar Pytest.

## Atualização de uma instalação existente

Faça backup do banco antes da atualização e mantenha a chave Django e as credenciais LTI existentes.

Esta reorganização não cria novas migrações nem renomeia identificadores de exercícios. Se você editou manualmente `tests.json`, `exercises/test_*.py` ou o template antigo na USP, guarde essas alterações e porte-as para os TOML/templates novos antes de atualizar; arquivos gerados antigos deixam de ser fonte da avaliação.

Atualize o código e execute `make prod-init`. As migrações convertem relatórios JSON legados. Não apague o volume do banco.

A migração `0005_latest_grade_only` remove a antiga coluna de maior nota e seu índice, preservando a última nota (`nota`), código, relatório, tentativas e contexto LTI. Retornos anteriormente confirmados com uma nota diferente da última ficam pendentes de reenvio. Faça backup antes de atualizar e não mantenha processos com código antigo gravando no banco migrado. Depois da atualização, uma nova submissão ou o comando `retry_lti_passbacks` transmite a última nota ao EdX.

Se o Django já roda diretamente no Linux como UID 1005 ou outro usuário, esse modo continua suportado com PostgreSQL: execute `make init` para atualizar dependências, iniciar o banco, preparar a imagem e aplicar migrações, e reinicie o serviço web usado pela infraestrutura. O próprio Django pode continuar no host. O importador do banco antigo foi retirado; arquivos de banco anteriores são preservados, mas não são lidos nem convertidos automaticamente.

As novas submissões são separadas por consumidor LTI, curso (`context_id`) e componente (`resource_link_id`), além de aluno/exercício. Registros antigos não continham esses identificadores: ficam preservados e são associados uma única vez ao primeiro contexto autenticado que reabrir aquele exercício para o aluno. Se o banco antigo reuniu vários cursos/componentes, não é possível reconstruir automaticamente a origem: confira essa associação antes de liberar acessos.

## Desenvolvimento local

Crie manualmente `.env` usando `.env.example` como referência e preencha as credenciais PostgreSQL e a chave Django. Para usar o simulador no host, defina `DJANGO_DEBUG=True`, `DJANGO_ALLOWED_HOSTS=localhost,127.0.0.1` e `POSTGRES_HOST=localhost`. `POSTGRES_PORT` deve ser igual à porta publicada em `POSTGRES_PORT_HOST` (5432 por padrão). Preserve as credenciais de um volume PostgreSQL existente.

```bash
make init
make start
```

Se `python3` no Linux aponta a uma versão antiga, selecione explicitamente um Python 3.13+ já instalado: `make init HOST_PYTHON=python3.13`. O instalador falha sem anunciar sucesso caso esse interpretador ou o suporte a `venv` esteja ausente. Não substitua o Python da distribuição. Um ambiente virtual antigo deve ser preservado como backup e recriado com o interpretador correto; não o atualize com `sudo pip`.

`make init` verifica `.env`, instala as dependências, inicia o PostgreSQL pelo Compose, valida o catálogo, prepara a imagem de correção e aplica as migrações. `make start` garante que o banco está ativo, atualiza a imagem, aplica migrações pendentes e inicia o servidor em `http://127.0.0.1:8000`. Neste modo, apenas o banco e os avaliadores rodam no Docker; o Django usa o venv no host. Para iniciar também a aplicação web em contêiner, use `make prod-init`.

O Django carrega `.env` sem sobrescrever variáveis exportadas pelo processo. Sem `DATABASE_URL`, exige `POSTGRES_DB`, `POSTGRES_USER` e `POSTGRES_PASSWORD`. A ausência dessas configurações interrompe a inicialização com uma mensagem indicando os campos faltantes; não há banco alternativo automático.

O simulador visual está em:

```text
http://127.0.0.1:8000/lti/test-launcher/
```

Escolha um exercício, escreva código ou carregue um arquivo `.py` em UTF-8. Se houver texto e um arquivo selecionado, o corretor usa o arquivo. A rota do simulador responde 404 com `DJANGO_DEBUG=False`.

`make test-lti` envia uma solução válida de fatorial ao servidor local. O script carrega as credenciais do `.env` e usa um aluno de teste novo. Para apontar a outro endereço, defina `AUTOGRADER_TEST_URL`. Um callback de teste só é enviado se `AUTOGRADER_TEST_OUTCOME_URL` estiver configurado.

## Testes

Após `make init`:

```bash
make test
# equivalente:
venv/bin/python -m pytest

```

Use Pytest para executar a suíte: ele aplica também as fixtures de ambiente em `tests/conftest.py`.

A suíte inclui autenticação LTI, passback XML/OAuth, formulário, upload, última nota, novas submissões após nota 10, feedback legível, retransmissão de nota, erros de infraestrutura, migração de banco e execução real em Docker. A concorrência de submissões é sempre verificada no PostgreSQL. O banco de teste é separado do banco da aplicação e normalmente se chama `test_<POSTGRES_DB>`; o usuário de teste PostgreSQL precisa poder criar bancos. `make test` verifica `.env` e inicia o banco antes da suíte. Não execute testes usando credenciais de produção.

A suíte fica em `tests/`: LTI/callback, contextos, submissões, persistência, instalação, catálogo, interface e avaliação. Os exercícios TOML são dados, não módulos coletados pela suíte. O Pytest de cada aluno é gerado somente no diretório temporário da avaliação. `tests/fixtures/usp_baseline.json` registra os hashes dos 32 Pytests anteriores para conferir que a conversão preservou casos e pesos.

Com o material original do curso disponível localmente, também é possível verificar os 32 exercícios com suas soluções de referência:

```bash
venv/bin/python tools/verify_reference_solutions.py
# ou:
venv/bin/python tools/verify_reference_solutions.py --reference-root /caminho/part_1
```

Essa verificação usa Docker e roda em série. O material original e suas respostas não são incluídos na imagem nem adicionados ao Git.

## Motor de correção e permissões

A imagem `edx-autograder-web:latest` já contém Pytest. Não há instalação de pacotes durante a correção.

Cada avaliação usa um container efêmero sem rede, com 128 MB de memória, 64 processos e até uma CPU. Os arquivos de código e testes são somente leitura. O relatório é gravado em um diretório separado. O limite total por avaliação Pytest é de 30 segundos, incluindo todos os casos. Há também um watchdog no container para interrompê-lo se o processo web for encerrado.

O container usa o UID do processo Django automaticamente e desativa `.pytest_cache`. Isso resolve o problema de permissão relatado na USP sem fixar o UID 1005 no código. Se necessário, `AUTOGRADER_CONTAINER_USER` permite um UID numérico ou UID:GID; um processo sem privilégios deve usar seu próprio UID.

Quando Django está em um container, o daemon Docker resolve os volumes no host. O Compose compartilha `/tmp/autograder` e o runner traduz esse caminho para `AUTOGRADER_TMP_DIR_HOST`, inclusive quando o caminho configurado no host é diferente.

O motor legado pode ser selecionado explicitamente com `AUTOGRADER_ENGINE=docker`. Falta de especificação Pytest não dispara troca silenciosa de motor. Sem Docker, o corretor retorna indisponibilidade e não grava uma nota zero. O fallback local exige `AUTOGRADER_ALLOW_LOCAL_FALLBACK=1`, é destinado somente a desenvolvimento e fica forçado a `0` no Compose.

## Notas, resultados e diagnóstico

Cada aluno tem uma submissão por exercício **e contexto LTI**, com a última nota, o código/resultado mais recente e o total de tentativas. Cada avaliação concluída substitui a anterior e tenta enviar sua nota ao EdX, mesmo se passar de 10 para 2 ou 0. Não há armazenamento separado da maior nota. Atualizações e retornos concorrentes são serializados para que um envio atrasado não restaure uma nota antiga.

O banco mantém também o destino de retorno (sem segredo nem assinatura OAuth), a confirmação/falha, a data da última tentativa e a última nota confirmada pelo LMS em escala 0–1, para diagnóstico/reenvio. Código e relatório correspondem à avaliação mais recente; não é um histórico completo de códigos/tentativas.

O aluno pode submeter novamente mesmo depois de nota 10. Somente o botão explícito de reenvio de nota reutiliza o resultado salvo sem executar o código novamente nem contar outra tentativa. Falhas operacionais do corretor continuam sem substituir a última nota por zero; um programa avaliado que falha nos testes pode receber zero normalmente.

O feedback mostra `Resposta esperada` e `Resposta obtida` em texto legível, preservando acentos e quebras de linha. Ausência de saída, função sem retorno e erros de execução têm explicações próprias, sem o relatório interno de asserções do Pytest. O HTML enviado pelo aluno é escapado na interface.

Relatórios antigos não são reexecutados nem reescritos pela migração; uma nova submissão gera o feedback no formato novo.

O administrador também pode recuperar retornos pendentes sem depender do token do navegador:

```bash
sh tools/compose.sh exec -T web python manage.py retry_lti_passbacks --dry-run
sh tools/compose.sh exec -T web python manage.py retry_lti_passbacks --limit 100
```

Para Django no host, use os mesmos comandos com `venv/bin/python manage.py`. Não há fila/agendamento automático: execute novamente após resolver a indisponibilidade do LMS. A confirmação local registra a resposta recebida naquele momento, não consulta alterações posteriores feitas diretamente no EdX.

`GET /health/` verifica o acesso ao banco. `make doctor` verifica banco, migrações pendentes e uma avaliação real em Docker com o motor configurado, sem criar alunos ou notas. Use `make prod-logs` para acompanhar erros. Conexões persistentes PostgreSQL são verificadas antes de serem reutilizadas após uma reinicialização do banco.

No modo host, execute também `venv/bin/python manage.py check_autograder` antes de reiniciar/liberar o serviço. A aplicação não configura o serviço de boot da USP: o administrador deve manter o serviço existente ou configurar um gerenciador de processos. O Compose usa a política de reinício dos containers; o daemon Docker precisa iniciar com o sistema.

`manage.py check --deploy` pode avisar sobre redirecionamento HTTPS e HSTS: neste modelo, essas políticas pertencem ao proxy TLS. Confira-as nesse proxy; não habilite redirecionamento interno cegamente, pois o healthcheck local usa HTTP.

### Checklist para a infraestrutura

- Backup consistente do banco e credenciais originais preservadas; migrações terminadas antes de permitir alunos.
- Usuário do serviço com acesso autorizado ao Docker, pasta compartilhada gravável e `make prod-init`/diagnóstico sem erros.
- TLS válido, DNS/IP corretos, proxy preservando URL/cabeçalhos e iframe permitido no EdX.
- Relógios sincronizados e saída HTTPS liberada para o callback; componente EdX configurado para receber notas.
- Disco disponível para banco, logs e imagens. Monitore/rotacione logs; nunca remova volumes do PostgreSQL para liberar espaço sem backup.
- Uma submissão real de homologação no EdX deve confirmar a nota na plataforma. Testes locais não validam firewall, TLS, prazos ou credenciais da USP.

Logs de diagnóstico LTI ficam desligados. `LTI_DEBUG=1` registra status do launch/callback sem imprimir segredo, token, XML completo ou código do aluno; desligue depois da investigação. Os atalhos de diagnóstico de assinatura/nota ficam limitados ao modo de desenvolvimento.

## Estrutura e configuração da versão USP

```text
config/settings.py           interface de configuração da aplicação Django
grader/                     HTTP, LTI, callback, persistência e execução
  legacy/                   motor anterior, selecionado explicitamente
  management/commands/      diagnóstico, catálogo e reenvio
courses/usp/
  exercises/*.toml           única fonte editável dos 32 exercícios
  templates/usp/iframe.html  HTML usado pela USP
  static/usp/iframe.css      aparência do iframe
  static/usp/iframe.js       editor/upload e interações
tests/                      testes do sistema; support/ contém o LMS simulado
tools/                      wrapper Compose e ferramentas de diagnóstico/referências
```

O arquivo `.env` fornece os valores da instalação; `config/settings.py` os lê uma vez na inicialização e expõe os settings consumidos pelo código. Variáveis exportadas pelo processo têm prioridade sobre `.env`. Depois de mudar configuração, reinicie a aplicação; no Compose, execute novamente `make prod-init`. Alterar apenas uma definição TOML não exige editar URLs nem reiniciar os workers no modo host. No Compose, os arquivos pertencem à imagem: reconstrua com `make prod-init` para distribuir alterações.

Na instalação normal, Nelson precisa editar apenas `.env`; não é obrigatório alterar `settings.py`. Os defaults de limites e caminhos da USP ficam em settings. Para personalizações via código, edite os settings correspondentes; não copie leituras de ambiente para views, runners ou comandos. Portas, volumes e identidades dos contêineres são consumidos pelo Compose antes do Django e permanecem em `docker-compose.yml`/`tools/compose.sh`.

### Inventário de configuração

| Valor | Onde é definido / lido | Finalidade e padrão |
| --- | --- | --- |
| `DJANGO_SECRET_KEY` | `.env` → `SECRET_KEY` | Obrigatório em produção; preserve a chave existente. |
| `DJANGO_DEBUG` | `.env` → `DEBUG` | `False` em produção; `True` somente no desenvolvimento. |
| `DJANGO_ALLOWED_HOSTS` | `.env` → `ALLOWED_HOSTS` | Domínios/IPs separados por vírgulas, sem protocolo ou porta. |
| `POSTGRES_DB` / `POSTGRES_USER` / `POSTGRES_PASSWORD` | `.env` → Compose e `DATABASES` | Credenciais do PostgreSQL; mantenha os valores do volume existente. |
| `POSTGRES_HOST` / `POSTGRES_PORT` | `.env` → `DATABASES` | No host: `localhost` e porta publicada. Compose força `db:5432`. |
| `POSTGRES_PORT_HOST` | `.env` → Compose | Porta publicada em 127.0.0.1; padrão `5432`. |
| `DATABASE_URL` | Ambiente → `DATABASES` | URL exclusivamente PostgreSQL; tem prioridade sobre as variáveis individuais. Deixe ausente no fluxo padrão documentado. |
| `LTI_PASSPORTS` | `.env` → setting de mesmo nome | Par, passaporte EdX ou JSON documentados acima. Aceita também dicionário se definido em settings. |
| `LTI_CONSUMER_KEY` / `LTI_SHARED_SECRET` | `.env` → settings | Alternativa de um único par. Defaults de exemplo existem somente com DEBUG. |
| `AUTOGRADER_ENGINE` | `.env` → setting | `pytest` (padrão) ou `docker` (compatibilidade explícita). Ambos usam o catálogo TOML. |
| `AUTOGRADER_EXERCISES_DIR` | Ambiente → setting | Padrão absoluto: `BASE_DIR/courses/usp/exercises`. No container, use um caminho existente na imagem. |
| `AUTOGRADER_IFRAME_TEMPLATE` | Ambiente → setting | Padrão `usp/iframe.html`, relativo ao carregador Django; nunca é escolhido por dados do aluno. |
| `AUTOGRADER_RUNNER_IMAGE` | Ambiente/Compose → setting | Padrão `edx-autograder-web:latest`; imagem previamente construída com Pytest. |
| `AUTOGRADER_TMP_DIR_HOST` | `.env` → Compose e setting | Diretório exclusivo do usuário no host; padrão do Compose `/tmp/autograder`. |
| `AUTOGRADER_TMP_DIR` | Ambiente/Compose → setting | Pasta vista pelo Django; Compose usa `/tmp/autograder`. No host, pode ficar ausente para usar o temporário do sistema. |
| `AUTOGRADER_CONTAINER_USER` | Ambiente → setting | Opcional, UID ou UID:GID; padrão é o UID do processo Django. Não fixe 1000/1005 sem necessidade. |
| `AUTOGRADER_WEB_PORT` | `.env` → Compose | Porta web publicada; padrão `8000`. |
| `AUTOGRADER_WEB_UID` / `AUTOGRADER_WEB_GID` | Wrapper → Compose | Descobertos com `id`; execute como o usuário do serviço. |
| `AUTOGRADER_DOCKER_SOCKET` / `AUTOGRADER_DOCKER_GID` | Ambiente/wrapper → Compose | Socket e seu grupo; socket padrão `/var/run/docker.sock`, grupo descoberto automaticamente. |
| `DJANGO_STATIC_ROOT` | Ambiente → `STATIC_ROOT` | Default host: `staticfiles/`; imagem: `/tmp/autograder-static`. Deve ser gravável pelo serviço. |
| `LTI_DEBUG` | Ambiente → setting | `0` por padrão; `1` para logs de diagnóstico. |
| `LTI_PASSBACK_DRY_RUN` / `LTI_BYPASS_SIGNATURE_VERIFICATION` | Ambiente → settings | Flags de diagnóstico, desativadas; só têm efeito com DEBUG=True. |
| `AUTOGRADER_ALLOW_LOCAL_FALLBACK` | Ambiente → setting | Desativado. Só com DEBUG=True; Compose força `0`. |
| `REQUESTS_CA_BUNDLE` / `HTTPS_PROXY` / `HTTP_PROXY` / `NO_PROXY` | Ambiente → Requests | CA e proxy de saída do callback; arquivo de CA precisa existir no contêiner. |
| `ENV_FILE` | Make/wrapper | Caminho do arquivo de ambiente; padrão `.env`. Não seleciona outro arquivo para Django nativo: neste modo, exporte as variáveis ou use `.env` na raiz. |
| `AUTOGRADER_ENV_FILE` | Wrapper → Compose | Caminho absoluto de env_file; calculado automaticamente. |
| `COMPOSE_PROJECT_NAME` | Ambiente → Compose | Opcional; preserve o nome da instalação para continuar usando o volume existente. |
| `HOST_PYTHON` | Make | Interpretador para criar o venv; padrão `python3`, mínimo 3.13. |
| `AUTOGRADER_TEST_URL` / `AUTOGRADER_TEST_OUTCOME_URL` / `AUTOGRADER_TEST_SOURCEDID` | Ambiente → `tools/lti_smoke.py` | Destinos/identificador opcionais do teste manual; não afetam submissões dos alunos. |

Os settings `AUTOGRADER_MAX_CODE_BYTES=262144`, `LTI_TOKEN_MAX_AGE=3600` e `LTI_NONCE_MAX_AGE=5400` são definidos diretamente em `settings.py`. Recursos da sandbox continuam fixados no runner (128 MB, 64 PIDs, uma CPU e limite total de 30 segundos). Não existem limites individuais por exercício nesta entrega.

### Procedimento de atualização para Nelson

1. Suspenda novas submissões e faça backup consistente. Use `sh tools/compose.sh exec -T db sh -c 'pg_dump -U "$POSTGRES_USER" "$POSTGRES_DB"' > backup-autograder.sql`. Confira o arquivo produzido.
2. Guarde alterações locais de exercícios/templates, preserve `.env`, o nome do projeto Compose e as credenciais. Não substitua `.env` pela versão de exemplo.
3. Atualize o código com `git pull --ff-only`. Se houver conflito, resolva-o antes de iniciar serviços. Adaptações particulares dos arquivos antigos precisam ser portadas para TOML/HTML novos.
4. Compare seu `.env` ao inventário acima. Esta etapa mantém os nomes das variáveis existentes e tem defaults para os caminhos novos.
5. Execute `make prod-init` com o mesmo usuário da instalação. Isso reconstrói a imagem, valida o catálogo, aplica migrações pendentes, coleta estáticos e verifica web/banco/avaliação.
6. Execute `make prod-status` e `make doctor`. Reabra um exercício no EdX e faça uma submissão de homologação antes de liberar os alunos. Se o LMS estiver indisponível, use a recuperação de callbacks documentada acima.

No modo Django nativo, use `make init HOST_PYTHON=python3.13`, depois `venv/bin/python manage.py check_autograder` e reinicie o serviço Gunicorn existente na infraestrutura. Não use runserver como servidor de produção. O comando `setup-env` continua compatível e apenas valida a existência do arquivo; `make check-env` é seu nome explícito.

## Cadastrar e manter exercícios

TOML foi escolhido por oferecer comentários, strings com várias linhas e um parser incluído no Python 3.13. YAML exigiria outra dependência; CSV não representa bem grupos, argumentos e saídas com várias linhas. O catálogo é validado sem importar testes ou executar código de aluno.

Crie `courses/usp/exercises/dobro.toml`:

```toml
title = "Dobro"
type = "script"
aliases = ["introcomp2024/dobro"] # opcional; não precisa alterar urls.py

cases = [
  { input = "2\n", expected = "4\n", weight = 0.4 },
  { input = "5\n", expected = "10\n", weight = 0.6 },
]
```

Cada caso recebe seu próprio peso: se apenas o primeiro passar, a nota será 4/10. Com um único caso, o peso pode ser omitido e vale 1. A soma dos pesos precisa ser 1. Resultados continuam sendo comparados pelo validador de saída existente, que respeita sinais e palavras, tolerando as diferenças já previstas de apresentação.

Para grupos tudo ou nada, use `groups` **em vez de** `cases` no nível superior:

```toml
title = "Máximo"
type = "function"
function = "maximo"

[[groups]]
name = "positivos"
description = "Máximo entre positivos"
weight = 0.8
cases = [
  { args = [2, 4], expected = 4 },
  { args = [9, 3], expected = 9 },
]

[[groups]]
name = "negativos"
weight = 0.2
cases = [{ args = [-2, -4], expected = -2 }]
```

O primeiro grupo ganha 8 pontos somente se seus dois testes passarem; o segundo ganha 2. Não coloque pesos nos casos internos dos grupos. Um grupo de um caso equivale a um caso pontuado individualmente. O peso de um único grupo também pode ser omitido. Para funções, `expected_none = true` representa retorno esperado None; não o combine com `expected`.

Para entradas extensas, TOML permite `[[groups.cases]]` e strings `"""` com quebras de linha reais. Há exemplos de programa e função nos próprios exercícios da USP. O nome do arquivo é o identificador permanente: renomeá-lo muda a identidade do exercício no banco/EdX. Títulos podem ser alterados livremente.

Valide e visualize o Pytest gerado:

```bash
make exercises-check
venv/bin/python manage.py check_exercises --exercise dobro --show
# Em produção:
sh tools/compose.sh exec -T web python manage.py check_exercises
```

A validação não abre conexão com o banco, não usa Docker e não grava arquivos gerados; a configuração PostgreSQL continua obrigatória para carregar o Django. Para corrigir, o sistema cria `test_spec.py` e copia o plugin de `grader/pytest_plugin.py` apenas para a pasta temporária. Os identificadores da USP e seus gabaritos/pesos foram preservados; não há mais `tests.json` nem arquivos Pytest duplicados no repositório. O motor legado permanece em `grader/legacy/`, consumindo o mesmo catálogo normalizado.

A URL nova é `/lti/exercises/dobro/`, também aceita sem barra. Os aliases continuam sob `/lti/`; por exemplo `/lti/introcomp2024/dobro`. As URLs antigas da USP e o endpoint `/lti/avaliacao/` com `exercise` ou `custom_exercise_id` continuam válidos. Não edite `urls.py` para adicionar exercícios. Aliases precisam ser únicos e não podem ocupar caminhos reservados (`avaliacao`, `exercises`, `test-launcher`) nem conter `..`, query string ou barra final.

## Personalizar o iframe da USP

Edite `courses/usp/templates/usp/iframe.html` e os arquivos `courses/usp/static/usp/iframe.css`/`iframe.js`. O HTML usa o carregador Django e a tag `static`; não há etapa de compilação de frontend. Para uma página alternativa, crie outro template sob `courses/usp/templates/` e defina seu nome relativo em `AUTOGRADER_IFRAME_TEMPLATE`.

Contrato do formulário: `method="POST"`, mesmo endpoint de launch como destino (a ausência de action preserva isso), `enctype="multipart/form-data"` para upload, token oculto `lti_token` e código `custom_student_code`, ou arquivo `code_file`. Um formulário separado com `retry_passback=1` e o token retransmite a nota sem reavaliar.

O contexto oferece `exercise_id`, `exercise_name`, `student_code`, `lti_token`, `resultado`, `nota_10`, `passou_count`, `total_count`, `passback_failed` e `can_retry_passback`. Os testes individuais têm `feedback`; as baterias têm `peso_exibicao`. Preserve o escape automático do Django: não use `safe` no código/feedback do aluno.

O formulário, o upload e os detalhes expansíveis funcionam sem JavaScript. O script local indica que a correção está em andamento. O resultado mostra a nota da tentativa e permite abrir os detalhes ou enviar novamente. No Studio, comece com um iframe de 320 px de altura e confira na largura real do curso. Ao abrir detalhes longos, deixe o aluno rolar a janela. Alterações nos estáticos em Compose exigem reconstrução/coleta via `make prod-init`.

Para carga maior de alunos simultâneos, fila de correções e retransmissão automática podem ser adicionadas futuramente. O fluxo desta versão continua síncrono.

