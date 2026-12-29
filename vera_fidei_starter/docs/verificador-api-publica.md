# Verificação pública de citações

O `POST /api/v1/verificar` exige uma chave válida no cabeçalho `X-VF-Api-Key`.
O corpo JSON recebe `citacao` e, opcionalmente, `autor`. Cada chamada bem-sucedida
pode criar um novo registro no histórico da conta. Repetir um pedido após
uma falha de conexão pode contar a mesma consulta outra vez.

## Antes de atribuir uma citação

Leia `status_code` junto de `author`, `work` e `reference.is_primary_source`.
Um trecho literal pode pertencer à introdução ou a outra pessoa.
Os códigos abaixo indicam pistas documentais. Nenhum deles confirma autoria.

| Código | Interpretação |
| --- | --- |
| `CITADA_EM_TEXTO_SECUNDARIO` | A passagem está em material de apoio, por exemplo uma nota. |
| `CITADA_POR_OUTRO_AUTOR` | Outra pessoa cita a frase e menciona o autor solicitado. |
| `ATRIBUICAO_NAO_VERIFICAVEL` | A cobertura disponível é insuficiente para verificar a atribuição. |
| `ATRIBUICAO_DUVIDOSA` | A investigação aponta uma diferença de autoria. Confira a explicação e a referência antes de concluir. |
| `AUTORIA_NAO_CONFIRMADA` | O verificador não pôde confirmar o autor solicitado. |

Para apresentar a leitura, preserve a sequência `context_before`,
`matched_excerpt`, `context_after`. Em uma tradução, `matched_translation`
é o texto traduzido e `matched_excerpt` é o trecho do original.
Quando o PDF não tem colunas, os campos de coluna ficam nulos. A rota pública
mantém o tipo textual de `reference.collection` e devolve uma string vazia
para a sigla interna `PT`. O registro do acervo e o histórico conservam a sigla.

## Consumo

`quota.used` informa quantas verificações a conta registrou no período,
incluindo a consulta atual quando gravada. `limit` e `remaining` são nulos
nos planos ilimitados. `period_start` e `resets_at` são datas com fuso.
Se o histórico ou a contagem falharem, o veredito ainda pode ser entregue
com `quota` nula. Nesse caso o consumo é desconhecido.

`GET /api/v1/status` informa `usage_count`, o total de usos da chave.
Esse contador tem escopo diferente do consumo mensal da conta. Uma busca
indisponível devolve HTTP 503 sem gravar uma verificação no histórico.

## Ensaio local com o Debate Smart

Em um ambiente de testes do backend, configure `DEBATE_SMART_DIR` com o
diretório de uma cópia local confiável do Debate Smart e execute
`python -m pytest tests/test_public_citations.py`. O ensaio opcional requer
Node.js com suporte a `Request` e `Response`. Sem a variável, só o teste
que depende do consumidor externo é omitido.

O teste usa FastAPI em processo, SQLite em memória e respostas controladas do
serviço de verificação. O processo Node importa as funções reais `sourceRequest`
e `veraSource`, substitui `fetch` por respostas locais e usa um marcador sem
valor de autenticação. Isso verifica o transporte e a apresentação dos dados.
A classificação final do Debate Smart e a fidelidade das traduções precisam
de validação independente.
