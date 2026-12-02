# `cleanup` — Guia do Usuário (Português)

> **Read in English:** [User Guide (`USER_GUIDE.md`)](./USER_GUIDE.md)

O `cleanup` é uma ferramenta de linha de comando (CLI) e biblioteca Python que filtra commits do Git à frente de uma branch base (como `master` ou `main`), remove commits provenientes de branches problemáticas ("sujas") ou listas de exclusão, e gera uma lista limpa, sem duplicatas e ordenada topologicamente, pronta para ser enviada diretamente ao `git cherry-pick`.

---

## Sumário

1. [Visão Geral e Como Funciona](#1-visão-geral-e-como-funciona)
2. [Pré-requisitos e Instalação](#2-pré-requisitos-e-instalação)
3. [Início Rápido](#3-início-rápido)
4. [Referência Completa de Argumentos (CLI)](#4-referência-completa-de-argumentos-cli)
5. [Fluxos de Uso Passo a Passo](#5-fluxos-de-uso-passo-a-passo)
6. [Integração com Git e Outras Ferramentas](#6-integração-com-git-e-outras-ferramentas)
7. [Uso Programático em Python](#7-uso-programático-em-python)
8. [Executando os Testes Automatizados e Build](#8-executando-os-testes-automatizados-e-build)
9. [Solução de Problemas e Perguntas Frequentes (FAQ)](#9-solução-de-problemas-e-perguntas-frequentes-faq)

---

## 1. Visão Geral e Como Funciona

### 1.1 Antes vs. Depois: Limpando Múltiplas Branches Contaminadas

Em fluxos reais de integração, uma branch problemática **`d`** raramente permanece isolada. Antes que a equipe perceba que `d` introduziu um erro, seus commits acabam se espalhando por outras branches de quatro formas diferentes:

- **Branch `d` (`d1 -> d2`) — Branch Suja / Problemática:** Introduziu uma regressão e deve ser totalmente expurgada (`-e "d"`).
- **Branch `a` (`a1 -> a2`) — Branch Saudável Independente:** Criada diretamente a partir da `master`.
- **Branch `b` (`d1 -> b1 -> b2`) — Ramificada a partir de `d`:** Criada a partir de `d1`, herdando o commit sujo `d1` seguido pelos commits saudáveis `b1` e `b2`.
- **Branch `c` (`c1 -> M_cd -> c2`) — Recebeu Merge de `d`:** Nasceu da `master`, fez merge de `d` gerando o commit de merge `M_cd` (trazendo `d1` e `d2` para seu histórico) e continuou com `c2`.
- **Branch `e` (`e1 -> d2'`) — Recebeu Cherry-Pick / Rebase de `d`:** Nasceu da `master`, adicionou `e1` e copiou `d2` via cherry-pick — gerando um **novo SHA `d2'`** que contém exatamente o mesmo diff defeituoso.

#### Antes: Grafo Contaminado do Repositório

```mermaid
flowchart LR
    classDef base fill:#dbeafe,stroke:#2563eb,color:#1e3a8a
    classDef good fill:#dcfce7,stroke:#16a34a,color:#14532d
    classDef bad fill:#fee2e2,stroke:#dc2626,color:#7f1d1d
    classDef merge fill:#fef3c7,stroke:#d97706,color:#78350f

    m0["m0 (master)"]:::base
    d1["d1 (sujo - branch d)"]:::bad
    d2["d2 (sujo - branch d)"]:::bad
    a1["a1 (saudável - branch a)"]:::good
    a2["a2 (saudável - branch a)"]:::good
    b1["b1 (saudável - branch b)"]:::good
    b2["b2 (saudável - branch b)"]:::good
    c1["c1 (saudável - branch c)"]:::good
    M_cd["M_cd (merge de d em c)"]:::merge
    c2["c2 (saudável - branch c)"]:::good
    e1["e1 (saudável - branch e)"]:::good
    d2p["d2' (cherry-pick de d2)"]:::bad

    m0 --> d1 --> d2
    m0 --> a1 --> a2
    d1 --> b1 --> b2
    m0 --> c1 --> M_cd --> c2
    d2 --> M_cd
    m0 --> e1 --> d2p
```

Visão em texto puro do mesmo grafo:

```text
                a1 ─── a2                      (branch a: limpa)
               ╱
              ╱        b1 ─── b2               (branch b: criada a partir do sujo d1)
             ╱        ╱
    m0 (master) ─── d1 ─── d2                  (branch d: PROBLEMÁTICA — expurgar!)
            │               ╲
            ├── c1 ──────── M_cd ─── c2        (branch c: fez merge da suja d)
            │
            └── e1 ─── d2'                     (branch e: cherry-pick de d2 -> novo SHA)
```

#### Destino de Cada Commit em `cleanup -m master -i "*" -e "d"`

| Commit(s) | Origem | Ação | Motivo |
| --- | --- | --- | --- |
| `m0` | `master` | **Ignorado** | Já pertence ao histórico de `--master` (`^master`) |
| `M_cd` | Commit de merge em `c` | **Descartado** | `--no-merges` omite nós de merge (evita erro `-m` no `cherry-pick` e impede que `M_cd` reaplique o diff de `d`) |
| `d1`, `d2` | Branch `d` (presentes em `b`, `c`) | **Expurgados** | Correspondência exata de **SHA** com os commits da branch `d` |
| `d2'` | Cherry-pick em `e` | **Expurgado** | Correspondência de diff via **`git patch-id --stable`** com `d2` (detectado mesmo com `SHA(d2') != SHA(d2)`) |
| `a1, a2, b1, b2, c1, c2, e1` | Trabalho saudável | **Mantidos** | Emitidos em ordem topológica do mais antigo ao mais novo (`a1` antes de `a2`, `b1` antes de `b2`, `c1` antes de `c2`) |

#### Depois: Nova Branch `clean-release` Reconstruída via `git cherry-pick`

Ao executar `git checkout -b clean-release master && cleanup -m master -i "*" -e "d" | xargs -r git cherry-pick`, o resultado é uma branch linear contendo apenas os commits saudáveis:

```mermaid
flowchart LR
    classDef base fill:#dbeafe,stroke:#2563eb,color:#1e3a8a
    classDef good fill:#dcfce7,stroke:#16a34a,color:#14532d

    m0["m0 (master)"]:::base --> a1["a1'"]:::good --> a2["a2'"]:::good --> b1["b1'"]:::good --> b2["b2'"]:::good --> c1["c1'"]:::good --> c2["c2'"]:::good --> e1["e1' (clean-release)"]:::good
```

```text
    m0 (master) ─── a1' ─── a2' ─── b1' ─── b2' ─── c1' ─── c2' ─── e1' (clean-release)
```

---

### 1.2 Pipeline Interno de Execução (Ponta a Ponta)

Internamente, o `cleanup` divide responsabilidades em três camadas: o orquestrador CLI (`src/cleanup/__init__.py`), o processador de comandos internos do Git e arquivos de log (`src/cleanup/processor/Git.py`) e o motor vetorizado de conjuntos em NumPy (`src/cleanup/processor/Set.py`).

```mermaid
flowchart TD
    CLI["Parser CLI (__init__.py): valida flags e uso único do stdin"]
    Repo["Git.__init__ e resolve_commit: valida repositório e resolve SHA da --master"]
    Sources["Resolução de Fontes (Git.py)"]
    IncBranches["match_branches(--include) -> B_inc"]
    ExcBranches["match_branches(--exclude) -> B_exc"]
    IncFiles["parse_commit_file(--file-include) -> F_inc"]
    ExcFiles["parse_commit_file(--file-exclude) -> F_exc"]
    CollectInc["collect_included_commits: rev-list --no-merges --topo-order --reverse ^master"]
    CollectExc["collect_excluded_commits: rev-list --no-merges ^master"]
    PatchID["compute_patch_ids: stream git diff-tree -p | git patch-id --stable"]
    SetEngine["Set.process (Set.py): dedup preservando ordem + máscaras NumPy ~np.isin"]
    Out["stdout: SHAs saudáveis de 40 caracteres (mais antigos primeiro) -> xargs -r git cherry-pick"]

    CLI --> Repo --> Sources
    Sources --> IncBranches & IncFiles --> CollectInc
    Sources --> ExcBranches & ExcFiles --> CollectExc
    CollectInc & CollectExc --> PatchID --> SetEngine --> Out
```

Detalhes importantes dessa arquitetura:
- **Ambiente Git higienizado:** Variáveis herdadas como `GIT_DIR` e `GIT_WORK_TREE` são removidas nas chamadas internas para garantir que `--repo` nunca seja desviado quando executado dentro de hooks do Git ou `git rebase -x`.
- **Streaming de diffs com memória constante:** `git diff-tree` envia os patches diretamente para `git patch-id --stable` via pipe do sistema operacional com threads concorrentes de `stdin`/`stderr`, evitando carregar diffs grandes na memória do Python e impedindo deadlocks de buffer.
- **Atalho inteligente:** Quando não há commits excluídos (ou `--no-patch-id` é informado), a etapa `diff-tree | patch-id` nem sequer é executada.

---

### 1.3 Por Dentro do Motor de Máscaras Booleanas NumPy (`Set.py`)

A função padrão `numpy.setdiff1d(base, exclude)` ordena strings de SHA **em ordem alfabética** (`00a1...` antes de `9f2c...`). Isso destrói a ordem histórica do Git: se o commit filho `a2` começar com `04...` e o commit pai `a1` começar com `f8...`, o `git cherry-pick` tentará aplicar `a2` antes de `a1` e falhará com conflito.

Em vez disso, `Set.process()` mantém arrays 1D paralelos (`np.str_`) na **ordem topológica exata** e aplica máscaras booleanas vetorizadas:

```text
Passo 1 — Candidatos sem duplicatas em ordem topológica + patch-ids alinhados:
  candidates     = [  a1  ,   a2  ,   d1  ,   b1  ,   b2  ,   c1  ,   d2  ,   c2  ,   e1  ,  d2'  ]
  candidate_pids = [ P_a1 ,  P_a2 ,  P_d1 ,  P_b1 ,  P_b2 ,  P_c1 ,  P_d2 ,  P_c2 ,  P_e1 ,  P_d2 ]

Passo 2 — SHAs e patch-ids a expurgar (vindos da branch suja d):
  excluded_shas  = [ d1, d2 ]
  excluded_pids  = [ P_d1, P_d2 ]

Passo 3 — Máscaras booleanas vetorizadas:
  sha_keep = ~np.isin(candidates, excluded_shas)
                 = [ True ,  True , False ,  True ,  True ,  True , False ,  True ,  True ,  True ]
                                      ▲                               ▲
                                (remove d1)                     (remove d2)

  pid_keep = ~(has_pid & np.isin(candidate_pids, excluded_pids))
                 = [ True ,  True , False ,  True ,  True ,  True , False ,  True ,  True , False ]
                                                                                              ▲
                                                                                 (remove cherry-pick d2'!)

Passo 4 — Máscara combinada (candidates[sha_keep & pid_keep]):
  resultado      = [  a1  ,   a2  ,   b1  ,   b2  ,   c1  ,   c2  ,   e1  ]   (ordem pai -> filho intacta!)
```

> **Proteção para commits vazios:** Commits criados com `git commit --allow-empty` não geram diff, então `git patch-id` não produz saída para eles (representado como `""`). A condição `has_pid = candidate_pids != ""` impede que dois commits vazios sem relação colidam em `"" == ""` — commits vazios são comparados apenas pelo SHA exato.

---

### 1.4 Exclusão por Branch (`--exclude`) vs. Exclusão por Arquivo (`--file-exclude`)

O `cleanup` diferencia intencionalmente entre expurgar **uma branch inteira** ou remover cirurgicamente **commits específicos listados em um arquivo**:

```text
Suponha que feat/pagamentos tenha:   m0 (master) ─── p1 (bom) ─── p2 (ruim!) ─── p3 (bom)

Caso A — Exclusão por branch:   cleanup -m master -i "feat/*" -e "feat/pagamentos"
  Expurga TODO o intervalo master..feat/pagamentos:
    ✗ p1   ✗ p2   ✗ p3   (nenhum commit de feat/pagamentos permanece)

Caso B — Exclusão por arquivo:  echo "<sha-do-p2>" > ruins.txt
                                cleanup -m master -i "feat/*" -fe ruins.txt
  Expurga APENAS o(s) commit(s) listado(s), preservando ancestrais e descendentes saudáveis:
    ✓ p1   ✗ p2   ✓ p3   (emite: p1, p3)
```

---

### 1.5 Ordenando Entradas Mistas (`--include` + `--file-include`)

Quando você fornece um arquivo gerado pelo `git log` (`--file-include`), surgem dois desafios:
1. O `git log` lista commits **do mais recente para o mais antigo** (`p3`, depois `p2`), o inverso do que o `git cherry-pick` precisa.
2. Se o arquivo listar apenas `p3` (sem `p1` nem `p2`), percorrer `master..p3` ingenuamente traria `p1` e `p2` sem terem sido solicitados.

O `cleanup` resolve ambos simultaneamente com uma interseção **Universo ∩ Permitidos**:

```text
  Branches B_inc (ex.: feat/a: a1 -> a2)      Arquivo F_inc (mais novo primeiro: [p3, p2], sem p1)
                     │                                                │
                     └──────────────────────┬─────────────────────────┘
                                            ▼
    Universo   U = git rev-list --no-merges --topo-order --reverse ^master (B_inc + F_inc)
                 = [ a1, a2, p1, p2, p3 ]   (do mais antigo ao mais novo, sem merges nem master)
                                            │
    Permitidos A = C_branches ∪ F_inc       │
                 = { a1, a2, p2, p3 }       (note: o ancestral p1 não listado NÃO está em A)
                                            ▼
    Candidatos Ordenados = U[np.isin(U, A)]
                         = [ a1, a2, p2, p3 ] (p2 reordenado antes de p3, e p1 fica de fora!)
```

---

## 2. Pré-requisitos e Instalação

### Requisitos
- **Python:** `>= 3.12`
- **Git:** `>= 2.20` disponível no `PATH`
- **Gerenciador de pacotes:** [`uv`](https://docs.astral.sh/uv/)

### Configuração do Ambiente (`uv`)

No diretório do projeto `cleanup`:

```bash
cd /caminho/para/CleanBranch/cleanup

# Cria/atualiza a .venv e instala as dependências
uv sync

# Verifica o funcionamento e exibe a ajuda completa
uv run cleanup --help
```

### Formas de Executar o `cleanup` em Qualquer Repositório

1. **Via `uv --directory` (sem precisar ativar a venv):**
   ```bash
   uv --directory /caminho/para/CleanBranch/cleanup run cleanup -r /caminho/do/repo -m master -i "*" -e "branch-suja"
   ```
2. **Ativando o ambiente virtual:**
   ```bash
   source /caminho/para/CleanBranch/cleanup/.venv/bin/activate
   cleanup -r /caminho/do/repo -m master -i "*" -e "branch-suja"
   ```
3. **Instalando globalmente para o seu usuário com `uv tool`:**
   ```bash
   uv tool install /caminho/para/CleanBranch/cleanup
   cleanup -r /caminho/do/repo -m master -i "*" -e "branch-suja"
   ```

---

## 3. Início Rápido

Crie uma nova branch limpa a partir da `master` e aplique todos os commits saudáveis, expurgando tudo o que veio da branch `feat/login-quebrado`:

```bash
cd /caminho/do/repo

# 1. Pré-visualize os commits sobreviventes (na ordem exata de aplicação)
cleanup -m master -i "feat/*" -i "fix/*" -e "feat/login-quebrado" \
  | xargs -r git log --no-walk=unsorted --oneline

# 2. Crie a nova branch limpa e aplique os commits via cherry-pick
git checkout -b release/limpa master
cleanup -m master -i "feat/*" -i "fix/*" -e "feat/login-quebrado" \
  | xargs -r git cherry-pick
```

> **Dica:** Sempre coloque padrões com curingas entre aspas (ex.: `-i "feat/*"`, `-i "*"`) para que o shell (`bash`/`zsh`) não tente expandir o `*` nos arquivos da pasta atual antes de chamar o `cleanup`.

---

## 4. Referência Completa de Argumentos (CLI)

```text
usage: cleanup [-h] [--repo PATH] [--master BRANCH] [--include GLOB]
               [--file-include FILE] [--exclude GLOB] [--file-exclude FILE]
               [--remotes] [--no-patch-id]
```

### Tabela de Opções

| Argumento / Aliases | Padrão | Repetível | Descrição |
| --- | --- | :---: | --- |
| `-r`, `--repo PATH` | `.` | Não | Caminho para o repositório Git alvo (working tree ou repositório bare). |
| `-m`, `--master BRANCH` | `master` | Não | Branch base, tag, referência remota (ex.: `origin/main`) ou SHA. Apenas commits à frente desta referência são avaliados. |
| `-i`, `--include GLOB` | *(nenhum)* | Sim | Padrão glob (`fnmatch`) de branches cujos commits à frente de `--master` devem ser incluídos. |
| `-fi`, `--file-include FILE` | *(nenhum)* | Sim | Caminho de arquivo (ou `-` para `stdin`) contendo lista de commits a incluir. |
| `-e`, `--exclude`, `-p`, `--purge GLOB` | *(nenhum)* | Sim | Padrão glob de branches sujas cujos commits à frente de `--master` devem ser expurgados. |
| `-fe`, `--file-exclude`, `-fp`, `--file-purge FILE` | *(nenhum)* | Sim | Caminho de arquivo (ou `-` para `stdin`) contendo commits específicos a expurgar. |
| `-R`, `--remotes` | `False` | Não | Também compara padrões `--include`/`--exclude` sem prefixo contra branches remotas (`refs/remotes/*`). |
| `--no-patch-id` | `False` | Não | Desativa a comparação de diff via `git patch-id` e filtra estritamente pelo SHA exato do commit. |
| `-h`, `--help` | — | Não | Exibe a documentação e exemplos práticos de integração com o Git. |

### Regras Importantes de Funcionamento

- **Ao menos uma fonte de inclusão é obrigatória:** Informe `--include` (`-i`) e/ou `--file-include` (`-fi`). Sem nenhum dos dois, o comando encerra com código `2` para evitar despejar todos os commits do repositório por engano.
- **Fontes de exclusão são opcionais:** Se `--exclude` e `--file-exclude` forem omitidos, o `cleanup` retorna todos os commits não-merge à frente de `--master` das fontes incluídas, sem duplicatas e em ordem topológica.
- **Diferença entre `--exclude` (branch) e `--file-exclude` (arquivo):**
  - `--exclude "feat/ruim"` expurga **todos** os commits de `feat/ruim` à frente da `--master`.
  - `--file-exclude commits_ruins.txt` expurga **apenas os commits listados no arquivo** (preservando commits ancestrais saudáveis que não estejam listados).
- **Branches locais vs. remotas:**
  - Por padrão, padrões sem prefixo como `-i "feat/*"` buscam apenas branches locais (`refs/heads/*`).
  - Padrões que começam explicitamente com o nome de um remoto (ex.: `-i "origin/feat/*"`) ou `refs/remotes/` buscam nas branches remotas automaticamente, mesmo sem `--remotes`.
  - Com `--remotes` (`-R`), padrões curtos como `-i "feat/*"` ou `-i "*"` buscam tanto em branches locais quanto remotas (`refs/remotes/*`), ignorando automaticamente referências simbólicas como `origin/HEAD`.
- **Uso único do `stdin` (`-`):** No máximo um argumento (`-fi -` ou `-fe -`) pode ler da entrada padrão (`stdin`) por execução.

### Códigos de Saída (Exit Codes)

| Código | Significado | `stdout` | `stderr` |
| :---: | --- | --- | --- |
| `0` | Sucesso (inclusive quando 0 commits saudáveis restam) | SHAs de 40 caracteres (ou vazio) | Avisos opcionais (ex.: padrão glob sem correspondência) |
| `1` | Erro de execução (repositório inválido, `--master` inexistente, arquivo ausente, SHA inválido) | Vazio | Mensagem de erro (`error: ...`) |
| `2` | Erro de uso na CLI (falta de `-i`/`-fi`, `-` usado duas vezes, flag desconhecida) | Vazio | Mensagem de uso do `argparse` |

---

## 5. Fluxos de Uso Passo a Passo

### Fluxo 1: Filtragem por Padrões de Branch

Inclua múltiplas famílias de branches e expurgue branches problemáticas em um único comando:

```bash
cleanup -r /caminho/do/repo -m main \
  -i "feat/*" \
  -i "fix/*" \
  -i "chore/*" \
  -e "feat/experimento-*" \
  -p "fix/migracao-quebrada"
```

### Fluxo 2: Usando Arquivos Gerados pelo `git log`

`--file-include` (`-fi`) e `--file-exclude` (`-fe` / `-fp`) reconhecem automaticamente **qualquer formato comum do `git log`** (incluindo BOM UTF-8, cores ANSI, comentários com `#`, SHAs abreviados de 7+ caracteres e arquivos mistos):

1. **Saída padrão completa do `git log`** (commits de merge e corpos de mensagem são ignorados com segurança):
   ```bash
   git -C /caminho/do/repo log master..feat/pagamentos > incluir.log
   ```
2. **Saída compacta `--oneline` (com ou sem `--graph` / `--decorate`):**
   ```bash
   git -C /caminho/do/repo log --oneline --graph --decorate master..feat/com-defeito > expurgar.log
   ```
3. **Lista pura de hashes (`git log --format=%H` ou `git rev-list`):**
   ```bash
   git -C /caminho/do/repo log --no-merges --format=%H master..feat/relatorios >> incluir.log
   ```
4. **Arquivo manual com comentários e SHAs curtos:**
   ```text
   # Hotfixes aprovados para entrar na release
   a1b2c3d4
   9f8e7d6c
   ```

Execute o `cleanup` passando os arquivos gerados (mesmo que o `git log` liste do mais novo para o mais antigo, o `cleanup` reordena automaticamente do mais antigo para o mais novo em ordem topológica):

```bash
cleanup -r /caminho/do/repo -m master -fi incluir.log -fe expurgar.log
```

### Fluxo 3: Filtrando Branches Remotas Após `git fetch`

Ideal para ambientes de CI ou repositórios recém-atualizados onde as branches existem apenas em `origin/*`:

```bash
git -C /caminho/do/repo fetch --all --prune

cleanup -r /caminho/do/repo \
  -m origin/main \
  --remotes \
  -i "feat/*" \
  -e "feat/reverter-*"
```

### Fluxo 4: Combinando Padrões de Branch com `stdin` (`-`)

Você pode enviar uma lista pontual via pipe (`stdin`) e combiná-la com padrões de branch na mesma execução:

```bash
# Expurga apenas os 2 últimos commits de feat/parcialmente-ruim mantendo o restante de feat/*
git -C /caminho/do/repo log -n 2 --format=%H feat/parcialmente-ruim \
  | cleanup -r /caminho/do/repo -m master -i "feat/*" -fp -
```

---

## 6. Integração com Git e Outras Ferramentas

### Aplicando Commits com `git cherry-pick`

- **Linux / GNU `xargs` (`-r` evita executar se a saída for vazia):**
  ```bash
  git checkout -b integracao-limpa master
  cleanup -m master -i "*" -e "branch-suja" | xargs -r git cherry-pick
  ```
- **macOS / BSD / Shell POSIX portável (funciona mesmo sem `xargs -r`):**
  ```bash
  git checkout -b integracao-limpa master
  commits=$(cleanup -m master -i "*" -e "branch-suja")
  [ -n "$commits" ] && git cherry-pick $commits
  ```
- **Fluxo em duas etapas com revisão prévia em arquivo (recomendado para grandes integrações):**
  ```bash
  # Passo 1: Salvar a lista filtrada
  cleanup -m master -i "*" -e "branch-suja" > commits-limpos.txt

  # Passo 2: Conferir os títulos dos commits na ordem exata em que serão aplicados
  xargs -r git log --no-walk=unsorted --oneline < commits-limpos.txt

  # Passo 3: Criar a nova branch e aplicar
  git checkout -b integracao-limpa master
  xargs -r git cherry-pick < commits-limpos.txt
  ```

### Inspecionando Commits Antes de Aplicar (`git log` / `git show`)

```bash
# Exibir resumo de uma linha na ordem exata de aplicação
cleanup -m master -i "feat/*" -e "feat/ruim" \
  | xargs -r git log --no-walk=unsorted --oneline --decorate

# Ver os arquivos alterados (--stat) em cada commit sobrevivente
cleanup -m master -i "feat/*" -e "feat/ruim" \
  | xargs -r git show --stat --oneline --no-patch
```

### Seleção Interativa de Branches com `fzf`

Escolha interativamente no terminal quais branches deseja expurgar usando `fzf -m`:

```bash
exclude_args=()
while IFS= read -r br; do
  [ -n "$br" ] && exclude_args+=(-e "$br")
done < <(git for-each-ref --format='%(refname:short)' refs/heads | fzf -m --prompt="Selecione as branches para expurgar > ")

cleanup -m master -i "*" "${exclude_args[@]}" \
  | xargs -r git log --no-walk=unsorted --oneline
```

### Teste Automatizado de Conflitos em CI (`git worktree`)

Valide em pipelines de CI se os commits saudáveis aplicam sem conflitos sobre `origin/main` usando uma worktree temporária, sem tocar na sua árvore de trabalho principal:

```bash
tmp_wt=$(mktemp -d)
git worktree add --detach "$tmp_wt" origin/main
trap 'git worktree remove --force "$tmp_wt"' EXIT

if cleanup -m origin/main --remotes -i "feat/*" -e "feat/quebrada" \
    | xargs -r git -C "$tmp_wt" cherry-pick; then
  echo "Todos os commits saudáveis foram aplicados sem conflitos!"
else
  echo "Conflito detectado durante o cherry-pick." >&2
  git -C "$tmp_wt" status --short >&2
  exit 1
fi
```

---

## 7. Uso Programático em Python

Além da interface de linha de comando, o pacote `cleanup` possui tipagem explícita e pode ser importado diretamente em scripts Python:

### Executando o Fluxo Completo em Memória (`cleanup.run`)

```python
import io
from cleanup import run

stdout_buf = io.StringIO()
stderr_buf = io.StringIO()

codigo = run(
    ["-r", "/caminho/do/repo", "-m", "master", "-i", "feat/*", "-e", "feat/suja"],
    stdout=stdout_buf,
    stderr=stderr_buf,
)

if codigo == 0:
    commits_limpos: list[str] = stdout_buf.getvalue().splitlines()
```

### Usando os Processadores `Git` e `Set` Diretamente

```python
import numpy as np
from cleanup.processor import Git, Set

git = Git("/caminho/do/repo")
master_sha = git.resolve_commit("master")

inc_refs, _ = git.match_branches(["feat/*"])
exc_refs, _ = git.match_branches(["feat/suja"])

incluidos = git.collect_included_commits(master_sha, inc_refs, file_commits=[])
excluidos = git.collect_excluded_commits(master_sha, exc_refs, file_commits=[])

patch_map = git.compute_patch_ids(np.concatenate([incluidos, excluidos]))
commits_saudaveis = Set(
    base=incluidos,
    exclude=excluidos,
    base_patch_ids=[patch_map.get(s, "") for s in incluidos.tolist()],
    exclude_patch_ids=[patch_map.get(s, "") for s in excluidos.tolist()],
).process()

print(commits_saudaveis.tolist())
```

---

## 8. Executando os Testes Automatizados e Build

O projeto conta com uma suíte completa de testes automatizados com `pytest`, cobrindo operações de conjuntos com NumPy, comandos internos do Git, parsing de arquivos de log e reconstrução real de branches via `git cherry-pick`.

```bash
cd /caminho/para/CleanBranch/cleanup

# Executar toda a suíte de testes com detalhes
uv run pytest -v

# Executar cada módulo de teste individualmente
uv run pytest tests/test_set.py -v    # Testes unitários do processador NumPy (Set)
uv run pytest tests/test_git.py -v    # Testes de integração Git e parser de arquivos git log
uv run pytest tests/test_cli.py -v    # Testes ponta a ponta da CLI + git cherry-pick real

# Filtrar testes por palavra-chave
uv run pytest -k "patch_id" -v

# Gerar pacotes distribuíveis (.tar.gz e .whl)
uv build
```

---

## 9. Solução de Problemas e Perguntas Frequentes (FAQ)

### `warning: --include pattern 'feat/*' matched no branches.`
- **Branches apenas remotas:** Por padrão, padrões sem prefixo buscam apenas em branches locais (`refs/heads/*`). Adicione `--remotes` (`-R`) ou use o prefixo do remoto (`-i "origin/feat/*"`).
- **Expansão de curingas pelo shell:** Sempre passe os padrões entre aspas (`-i "feat/*"`) para que o shell não expanda o `*` antes de executar o `cleanup`.

### `error: Unknown revision or branch 'master'`
- O repositório provavelmente utiliza `main` ou `develop` (ou possui apenas `origin/master` sem branch local). Informe `-m main` ou `-m origin/master`.

### O `cleanup` terminou com código `0` e não imprimiu nada
- Todos os commits das fontes incluídas já estão na branch `--master`, ou todos os candidatos foram removidos pelos filtros `--exclude` / `--file-exclude`. O código de saída `0` com `stdout` vazio é intencional para que `xargs -r git cherry-pick` não falhe quando não houver nada a aplicar.

### O `git cherry-pick` parou com conflito de merge
- Isso ocorre quando um commit saudável (por exemplo, `b1` na branch `b`) alterou exatamente as mesmas linhas criadas ou modificadas por um commit expurgado (`d1` da branch suja `d`).
- Resolva normalmente pelo Git:
  1. Verifique os arquivos em conflito com `git status`.
  2. Edite os arquivos mantendo apenas o código saudável desejado.
  3. Execute `git add <arquivos>` e `git cherry-pick --continue` (ou `git cherry-pick --abort` para cancelar).

### Por que um commit de uma branch saudável foi removido mesmo tendo um SHA diferente dos commits da branch suja?
- Por padrão, o `cleanup` expurga commits comparando **tanto o SHA quanto o `git patch-id --stable`**. Se alguém fez cherry-pick ou rebase de um commit da branch suja para uma branch saudável (ou aplicou um diff idêntico), o `cleanup` identifica a equivalência do patch e o remove automaticamente. Caso queira comparar estritamente pelo SHA exato, adicione a flag `--no-patch-id`.
