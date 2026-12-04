# Monitor de vagas com n8n

MVP em Python 3.11+ que recebe alertas normalizados do n8n, valida e pontua
vagas, adapta o currículo com base exclusiva em `base_resume.json` e devolve
uma mensagem e PDF para o n8n enviar ao Telegram. A candidatura continua
100% manual.

## Fluxo

1. Uma vez por dia, o Python consulta Google Jobs via SerpApi usando os termos
   e a localização de `config/companies.json`, e envia cada vaga candidata ao
   Webhook Trigger do n8n.
2. O n8n recebe a vaga e chama o Python em `/process-job`.
3. Python valida e pontua a vaga; somente se atingir `MIN_MATCH_SCORE`, adapta
   o currículo e devolve mensagem e PDF em Base64.
4. O n8n envia o PDF com a mensagem como legenda em um único envio ao Telegram;
   depois chama `/delivery-status` para registrar a entrega no SQLite.

Falhas explícitas no POST ao n8n são tentadas novamente após cinco minutos.
Após uma resposta HTTP 2xx, a vaga não é enviada automaticamente ao n8n outra
vez. Antes de retornar o PDF, o Python também reserva a entrega pelo ID da vaga;
reprocessamentos desse mesmo ID não geram um segundo envio ao Telegram, mesmo
que o callback final falhe. Isso prioriza evitar duplicatas: se uma execução
falhar depois da reserva e antes de entregar o PDF, confira a execução no n8n
antes de fazer qualquer recuperação manual.

O projeto não acessa páginas autenticadas nem contorna login, CAPTCHA ou
proteções anti-bot. A busca automática usa somente SerpApi. O mesmo Webhook
Trigger pode receber vagas normalizadas de outras fontes autorizadas.

### Prioridade de frameworks frontend

O matcher prioriza vagas de Frontend que incluam React. Vagas focadas em
Angular, Vue ou PHP sem mencionar React recebem nota máxima de 59 e não seguem
para o Telegram. Vagas que incluam React junto com essas tecnologias continuam
elegíveis; o filtro não exige exclusividade de React.

Vagas com data de publicação conhecida acima de 14 dias são excluídas antes
da pontuação, tanto na busca automática quanto no webhook. Vagas sem data ou
com uma data em formato não reconhecido são mantidas para evitar descartar
oportunidades recentes quando a fonte omite a informação.

Vagas focadas em desenvolvimento de aplicativos mobile/nativos (Android, iOS,
React Native, Flutter e equivalentes) são descartadas antes do matcher. Vagas
Web continuam elegíveis quando apenas mencionam layout responsivo, mobile web,
design mobile-first ou colaboração com equipes mobile.

### Filtro de inglês

Vagas que indiquem inglês como requisito obrigatório são descartadas antes da
pontuação, tanto na busca automática quanto em vagas enviadas ao webhook.
Menções explicitamente opcionais — como “diferencial”, “desejável” ou “nice
to have” — não eliminam a vaga. O filtro examina o texto recebido da vaga; se
a fonte não trouxer os requisitos completos, a detecção pode não identificar
uma exigência que não esteja presente no payload.

### Cargos excluídos

Vagas cujo **título** indique senioridade Sênior/Senior/Sr., Especialista/
Specialist, Gestor/Gerente/Manager ou Tech Lead/Líder Técnico são descartadas
antes do matcher, tanto na busca SerpApi quanto no webhook. A verificação é
feita no título, não na descrição: uma vaga de Desenvolvedor Frontend não é
eliminada só porque menciona pessoas sêniores ou gestores com quem irá colaborar.

```mermaid
flowchart LR
    S["Python: busca SerpApi"] --> W["Webhook Trigger"]
    W --> P["Process job in Python"]
    P --> I{"Atingiu nota mínima?"}
    I -- "Não" --> X["Encerrar sem notificação"]
    I -- "Sim" --> C["Prepare adapted resume PDF"]
    C --> D["Send PDF with message caption"]
    D --> R["Confirm Telegram delivery"]
```

## Execução local sem Docker (fluxo recomendado e testado)

Neste modo, o n8n e o Python rodam no mesmo computador. O Python escuta em
`127.0.0.1:8765`; o n8n recebe vagas em `127.0.0.1:5680`.

### 1. Preparar o Python e as configurações

Requer Python 3.11+. Em algumas distribuições Linux, o WeasyPrint também
precisa de dependências nativas, como Pango e Cairo.

Na raiz do projeto:

```bash
python3.11 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
cp -n .env.example .env
cp -n base_resume.example.json base_resume.json
```

Edite `base_resume.json` com seus dados reais. No `.env`, configure:

- `N8N_INGEST_TOKEN`: token aleatório forte, com pelo menos 24 caracteres.
  Guarde somente o token, sem o prefixo `Bearer`.
- `SERPAPI_API_KEY`: sua chave da SerpApi.
- `N8N_JOB_WEBHOOK_URL`: URL de produção do Webhook, por padrão
  `http://127.0.0.1:5680/webhook/normalized-job-relay`.

Não compartilhe nem comite `.env` ou `base_resume.json`. Sem `OPENAI_API_KEY`,
o matcher e a adaptação do currículo usam regras determinísticas.

Com `OPENAI_API_KEY`, o modelo também prioriza competências, bullets e projetos
mais relevantes para cada vaga. Para proteger a integridade do currículo, ele
somente pode reordenar conteúdo que já existe em `base_resume.json`: não escreve
novas competências ou experiências nem altera cargos, empresas, datas ou textos
originais. A API recebe a descrição da vaga e conteúdo profissional selecionado
do currículo, sem os campos de contato, datas ou empregadores; se a chamada
falhar ou retornar índices inválidos, o sistema registra o erro e mantém a
ordenação determinística.

### 2. Importar e configurar o workflow no n8n

Inicie o n8n em outro terminal:

```bash
N8N_LISTEN_ADDRESS=127.0.0.1 N8N_PORT=5680 npx n8n
```

Abra `http://localhost:5680`, faça login e importe
[normalized-job-relay.example.json](./n8n/normalized-job-relay.example.json).
Configure os nós antes de ativar o workflow:

Se já importou uma versão anterior, importar o JSON novamente não atualiza
automaticamente o workflow existente: importe-o como novo ou edite o workflow
ativo para usar o envio único de documento com legenda descrito abaixo.

1. **Webhook — Receive normalized job from Python or alert source**
   - Método: `POST`; caminho: `normalized-job-relay`.
   - Autenticação: **Header Auth**. Crie ou selecione uma credencial com nome
     de cabeçalho `Authorization`. Defina o valor como `Bearer`, seguido
     de um espaço e do valor de `N8N_INGEST_TOKEN`.
   - Copie a **Production URL** para `N8N_JOB_WEBHOOK_URL` no `.env`.
     Não use a Test URL nem `/webhook-test/...`.
2. **Nós HTTP Python** — `Process job in Python` e `Confirm Telegram delivery`:
   - Em execução local, mantenha as URLs `http://127.0.0.1:8765/process-job` e
     `http://127.0.0.1:8765/delivery-status`.
   - Selecione a mesma credencial Header Auth; ela envia o cabeçalho
     `Authorization` com o prefixo `Bearer` e o token, separados por um espaço.
3. **Nó Telegram** — `Send adapted resume to Telegram`:
   - Selecione a credencial do bot Telegram.
   - Preencha o Chat ID numérico correto. Para conversa privada, primeiro
     envie `/start` ao bot.
   - A mensagem formatada vai como legenda do PDF para que descrição e
     currículo cheguem juntos em um único envio. O Telegram limita legendas a
     1024 caracteres.
4. Salve e **ative** o workflow. O webhook de produção só inicia execuções com
   o workflow ativo.

### 3. Iniciar e acompanhar

Com o n8n configurado e ativo, volte ao terminal do projeto:

```bash
source .venv/bin/activate
python main.py
```

Mantenha os dois terminais abertos. O Python inicia a API e, se
`SERPAPI_API_KEY` e `N8N_JOB_WEBHOOK_URL` estiverem configuradas, faz uma busca
imediata (no máximo uma busca bem-sucedida por dia) e depois agenda as buscas
diárias às 09:00 no fuso `America/Sao_Paulo`. A configuração atual usa cinco
consultas por ciclo. Uma vaga só é enviada ao n8n se passar pelos filtros
configurados.

Confira `GET http://127.0.0.1:8765/health` e a página **Executions** do n8n.
Uma resposta 2xx do Webhook confirma que ele recebeu o evento, não que o nó
Telegram terminou. A entrega só fica registrada depois do envio conjunto da
legenda e do PDF.

### 4. Testar o webhook manualmente

Esse teste inicia uma execução imediatamente, sem esperar a busca diária.
Execute no terminal do projeto; `source .env` exporta os valores apenas para
essa sessão do terminal:

```bash
set -a
source .env
set +a

curl -i -X POST "$N8N_JOB_WEBHOOK_URL" \
  -H 'Content-Type: application/json' \
  -H "Authorization: $(printf '%s %s' 'Bearer' "$N8N_INGEST_TOKEN")" \
  --data '{
    "source": "SerpApi",
    "title": "Desenvolvedor Frontend Pleno",
    "company": "Empresa de teste",
    "url": "https://example.com/vaga-teste-manual-001",
    "description": "React, TypeScript, testes e integração com APIs REST.",
    "location": "Remoto",
    "work_model": "Remoto"
  }'
```

Troque o sufixo da URL de teste em cada nova tentativa. Confira a execução no
n8n: se a nota atingir `MIN_MATCH_SCORE`, devem chegar a mensagem e o PDF pelo
Telegram; se não atingir, o ramo Telegram não executa. Não cole o comando
expandido nem o conteúdo do `.env` em logs ou mensagens, pois contêm tokens.

## Docker Compose (opcional)

Requer Docker Engine e Docker Compose acessíveis ao usuário. Antes de migrar o
n8n que já está rodando, exporte o workflow. O Compose inicia um n8n separado,
com volume próprio: workflows e credenciais existentes não são migrados
automaticamente. Credenciais terão de ser recriadas no novo n8n.

Na raiz do projeto:

```bash
cp -n .env.example .env
```

Edite `.env` e defina `N8N_INGEST_TOKEN` com um token aleatório forte,
`SERPAPI_API_KEY` com a chave SerpApi e `N8N_JOB_WEBHOOK_URL` com a Production
URL do Webhook no n8n. Mantenha seu currículo real em `base_resume.json`; o
Compose monta esse arquivo como somente leitura. O `.env` e o currículo pessoal
não são incluídos na imagem.

Se já existe uma instância n8n ocupando a porta 5678, pare-a após exportar o
workflow. Depois inicie os dois serviços:

```bash
docker compose up --build -d
docker compose ps
docker compose logs -f python n8n
```

Abra `http://localhost:5678`, faça a configuração inicial e importe
[normalized-job-relay.example.json](./n8n/normalized-job-relay.example.json).
Crie no n8n uma credencial **Header Auth** com:

- Name: `Authorization`

Configure o valor como a palavra `Bearer`, seguida por um espaço e pelo
token de `N8N_INGEST_TOKEN`; no `.env`, guarde somente o token, sem prefixo.
Selecione essa credencial no Webhook Trigger e nos dois nós HTTP Python.
Recrie também a credencial do bot Telegram e configure o chat ID no nó Telegram
que envia o documento com a mensagem como legenda.

Para Docker Compose, altere os dois nós HTTP Python para
`http://python:8765/...` e configure `N8N_JOB_WEBHOOK_URL` como
`http://n8n:5678/webhook/normalized-job-relay`. Use o nome DNS do serviço na
rede privada, não `localhost`.

O Compose mantém os dados em volumes. Para parar sem apagar dados:

```bash
docker compose down
```

Não use `docker compose down -v`, pois isso apaga os volumes do n8n, banco e
PDFs. Para conferir a API dentro da rede:

```bash
docker compose exec python python -c "import urllib.request; print(urllib.request.urlopen('http://127.0.0.1:8765/health').read().decode())"
```

Se `docker compose` falhar com “permission denied” no socket do Docker, seu
usuário não tem acesso ao daemon. Solicite ao administrador acesso apropriado
ao Docker ou a configuração de Docker rootless; não altere permissões amplas
do socket manualmente.

## API e busca

A API Python expõe `GET /health`, `POST /process-job` e
`POST /delivery-status` na porta `N8N_INGEST_PORT` (padrão 8765). As rotas
POST exigem `N8N_INGEST_TOKEN`. `JOB_SEARCH_CONFIG` aponta para os termos e a
localização em `config/companies.json`. Configure `SERPAPI_API_KEY` no `.env`;
não coloque a chave nos nós nem no JSON exportado do n8n.

### Formato da mensagem no Telegram

Toda notificação usa o mesmo formato:

```text
Vaga: Desenvolvedor Frontend Pleno
Empresa: Empresa Exemplo
Aderência: 88/100
Contrato: CLT
Senioridade buscada: Pleno
Link para inscrição
```

Contrato é exibido como CLT ou PJ quando o tipo está explícito no campo da vaga
ou no trecho da descrição que informa regime/modalidade de contratação. Valores
como `Full-time` não são convertidos em CLT/PJ; sem indicação explícita aparece
`Não informado`.
Senioridade é lida primeiro do título e, se ausente, da descrição. Quando a
fonte não trouxer esse dado, aparece `Não informado`.

O serviço limita cada consulta aos resultados de uma página do Google Jobs e
deduplica vagas antes de encaminhá-las ao matcher. O número de chamadas por
ciclo é igual ao número de termos em `search_keywords`. A configuração ativa
em `config/companies.json` tem cinco termos focados em Frontend e Fullstack:
são cinco chamadas por ciclo e, com uma busca diária durante 30 dias,
aproximadamente 150 chamadas por mês,
sem contar novas tentativas em caso de falhas transitórias. Confira a cota e
os limites vigentes na página oficial de
[planos SerpApi](https://serpapi.com/pricing).

## Formato de vaga

O workflow envia exatamente uma vaga JSON:

```json
{
  "source": "LinkedIn",
  "title": "Desenvolvedora Frontend Pleno",
  "company": "Empresa Exemplo",
  "url": "https://www.linkedin.com/jobs/view/123456/",
  "description": "Requisitos e responsabilidades...",
  "location": "Remoto",
  "work_model": "Remoto",
  "employment_type": "CLT"
}
```

O Webhook Trigger encaminha cada payload ao `/process-job`. Para alertas
externos normalizados, `source` pode ser `LinkedIn` ou `Indeed`; para vagas
descobertas pelo buscador, a origem é `SerpApi`. Em todos os casos `title` e
`url` são obrigatórios.

## Segurança e integridade do currículo

- Não exponha a API Python diretamente à Internet. No Compose, ela não publica
  porta no host; a porta do n8n é vinculada a localhost.
- Gere um token forte, não o inclua em exports do workflow e não comite `.env`.
- Frontend é avaliado para nível Pleno; vagas exclusivamente Backend só
  avançam quando explicitamente Júnior.
- Fullstack com foco em Frontend ou equilíbrio compatível pode avançar;
  requisitos de Backend sênior/infraestrutura pesada são penalizados.
- O foco de busca e pontuação é Frontend; Fullstack permanece elegível. IA
  aplicada é bônus somente quando a vaga também é Frontend/Fullstack e nunca
  anula penalidades de Backend sênior. Vagas exclusivas de IA não são termos
  da busca. ML clássico/pesquisa pesada é penalizado.
- React é a prioridade frontend; vagas focadas em Angular, Vue ou PHP sem React
  são limitadas a 59 pontos.
- Vagas de desenvolvimento de apps mobile/nativos são excluídas; frontend Web
  responsivo ou mobile-first permanece elegível.
- Títulos Sênior/Senior/Sr., Especialista/Specialist, Gestor/Gerente/Manager
  ou Tech Lead/Líder Técnico são excluídos antes da pontuação.
- O headline é alinhado à vaga, mas cargos anteriores, empresas, datas e
  competências não são inventados.
- Com OpenAI configurado, competências e bullets existentes são ordenados por
  relevância para a vaga; nenhum texto profissional é reescrito pelo modelo.
- O PDF usa uma única coluna, seções com títulos textuais e listas simples; isso
  melhora a extração de conteúdo, mas não garante aprovação em todo ATS ou
  convocação para entrevista.

## Estrutura

- `collector/n8n_webhook.py`: API de processamento chamada pelo n8n.
- `collector/runner.py`: coletor SerpApi e filtragem de vagas.
- `collector/scheduler.py`: envio periódico de vagas ao Webhook Trigger n8n.
- `collector/serpapi.py`: integração com Google Jobs via SerpApi.
- `matcher/`: avaliação de aderência e senioridade.
- `tailor/`: adaptação do currículo usando apenas os dados-base.
- `renderer/`: geração de PDF legível por ATS.
- `notifier/`: formatação da mensagem que o n8n envia ao Telegram.
- `storage/`: estado e deduplicação em SQLite.
- `n8n/`: workflow importável de exemplo.

## Testes

```bash
pip install pytest
pytest
```
