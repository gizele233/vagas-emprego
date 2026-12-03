# Regras do Projeto — Automação de Monitoramento de Vagas e Currículo ATS

## 1. Objetivo e Arquitetura
Este projeto em Python 3.11+ monitora vagas de emprego em tempo real (Gupy, Indeed, APIs de ATS como Greenhouse/Lever/Ashby e GitHub Issues), avalia aderência ao perfil da candidata, adapta o currículo para formato PDF otimizado para ATS e envia o pacote completo via Telegram para candidatura 100% manual.

### Fluxo Modular
- `collector/`: Coleta assíncrona com `httpx` (e `playwright` opcional para Indeed), deduplicação e persistência em SQLite (`jobs.db`).
- `matcher/`: Classificação de aderência (0–100) usando LLM, avançando apenas vagas com nota `>= 70`.
- `tailor/`: Adaptação do JSON do currículo baseada estritamente no `base_resume.json`.
- `renderer/`: Geração de PDF limpo e legível por sistemas ATS (`output/CV_[Empresa]_[Cargo].pdf`).
- `notifier/`: Envio da vaga formatada + arquivo PDF via Telegram Bot API.

## 2. Regras Críticas de Negócio e Ética (Obrigatórias)
- **Integridade do Currículo (`tailor/`):** NUNCA invente experiências profissionais, empresas, datas, métricas, certificações ou habilidades que não existam no `base_resume.json`.
- **Cargos Reais vs. Cargo Alvo:** Mantenha os cargos oficiais das experiências anteriores exatamente como constam no `base_resume.json`. Adapte apenas o título/headline alvo no topo do currículo para espelhar o título exato da vaga (`job.title`), normalizando apenas códigos internos ou emojis.
- **Senioridade Assimétrica (`matcher/` e `tailor/`):**
  - Frontend: **Pleno** (React.js, TypeScript, JavaScript, Design Systems, Redux/Context API, testes).
  - Backend: **Júnior** (Python, Node.js, Java/Spring Boot, APIs REST/GraphQL, BFFs, SQL).
  - Vagas Fullstack devem receber nota alta se tiverem foco predominante em Frontend ou equilíbrio Júnior/Pleno, e penalizadas se exigirem arquitetura Backend sênior/distribuída pesada.
- **Prioridade de busca:** priorizar vagas Frontend; manter Fullstack como foco secundário e não pesquisar cargos exclusivos de IA.
- **Prioridade de frameworks:** priorizar React; limitar a nota a menos de 60 em vagas Frontend/Fullstack focadas em Angular ou Vue sem React. Vagas que incluem React junto a outras frameworks continuam elegíveis.
- **Prioridade de stack:** limitar a 59 a nota de vagas focadas em PHP (incluindo Laravel, Symfony, WordPress ou Drupal) sem React; vagas React com PHP incidental ou como diferencial opcional continuam elegíveis.
- **Escopo de Frontend:** excluir cargos focados em desenvolvimento de apps mobile/nativos (Android, iOS, React Native, Flutter); manter vagas Web que só mencionam responsividade, mobile web/mobile-first ou colaboração com equipe mobile.
- **Títulos excluídos:** descartar antes da pontuação cargos cujo título indique Especialista/Specialist, Gestor/Gerente/Manager ou Tech Lead/Líder Técnico; não excluir vaga por essas palavras aparecerem somente na descrição.
- **Filtro de IA Aplicada:**
  - Usar IA aplicada a produto, interfaces para agentes, `CrewAI`, `MCP`, `n8n`, `Make` ou engenharia de prompt apenas como bônus em vagas Frontend/Fullstack, sem anular penalidades de Backend avançado ou transformar cargos exclusivos de IA em vagas frontend.
  - Penalizar vagas que exijam Machine Learning clássico, treinamento de modelos do zero ou Data Science avançado.

## 3. Padrões Técnicos
- Utilize `pydantic` para validação de schemas entre módulos (`JobPosting`, currículo adaptado, resposta do `matcher`).
- Utilize `sqlite3` para controle de estado (vagas coletadas, pontuadas e notificadas) evitando duplicidades.
- Trate falhas e rate limits (`HTTP 429` / bloqueios anti-bot) de forma isolada por coletor, garantindo que a falha de uma fonte (ex: Indeed) não interrompa as demais.
- Mantenha o template HTML/CSS do `renderer/` simples, sem tabelas complexas, colunas quebradas ou elementos gráficos que prejudiquem a leitura por sistemas ATS.