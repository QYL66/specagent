param([ValidateSet('Vector','PgHybrid','Keyword','Hybrid')][string]$RetrievalMode = 'PgHybrid')

. (Join-Path $PSScriptRoot 'Local-Environment.ps1')

Initialize-LocalCredentials
$services = @('postgres', 'redis', 'rustfs', 'rmqnamesrv', 'rmqbroker')
if ($RetrievalMode -in @('Keyword','Hybrid')) {
    $ComposeOptions += @('-f', (Join-Path $SetupDir 'compose-retrieval.yaml'))
    $services += 'elasticsearch'
    if ($RetrievalMode -eq 'Hybrid') {
        if (-not $env:BAILIAN_API_KEY) { throw 'Hybrid mode requires BAILIAN_API_KEY.' }
        $services += @('neo4j', 'lightrag')
    }
}
Invoke-SpecAgentCompose up -d --pull never --wait --wait-timeout 240 @services

$existingTopics = Invoke-SpecAgentCompose exec -T rmqbroker sh mqadmin topicList -n rmqnamesrv:9876
foreach ($topic in @('knowledge-document-chunk_topic','knowledge-base-cleanup_topic','message-feedback_topic')) {
    if ($topic -notin $existingTopics) {
        $created = Invoke-SpecAgentCompose exec -T rmqbroker sh mqadmin updateTopic -n rmqnamesrv:9876 -b 127.0.0.1:20911 -t $topic
        if (($created -join "`n") -notmatch 'create topic .* success') {
            throw "RocketMQ topic initialization failed for $topic."
        }
    }
}

$s3Ready = $false
for ($attempt = 0; $attempt -lt 35; $attempt++) {
    & curl.exe --silent --fail --max-time 3 --output NUL 'http://127.0.0.1:29000/health'
    if ($LASTEXITCODE -eq 0) { $s3Ready = $true; break }
    Start-Sleep -Seconds 1
}
if (-not $s3Ready) { throw 'SpecAgent RustFS is not ready.' }

$dbArgs = @('exec','-T','postgres','psql','-X','-U','postgres','-d','store_agent','-v','ON_ERROR_STOP=1')
$schemaExists = Invoke-SpecAgentCompose @dbArgs -Atc "SELECT CASE WHEN to_regclass('public.t_user') IS NULL THEN 0 ELSE 1 END;"
if (($schemaExists | Select-Object -Last 1) -eq '0') {
    $sqlDir = Join-Path $RepoDir 'resources\database'
    Invoke-SpecAgentCompose cp (Join-Path $sqlDir 'schema_pg.sql') 'postgres:/tmp/specagent-schema.sql'
    Invoke-SpecAgentCompose cp (Join-Path $sqlDir 'init_data_pg.sql') 'postgres:/tmp/specagent-initial-data.sql'
    Invoke-SpecAgentCompose @dbArgs --single-transaction -f /tmp/specagent-schema.sql -f /tmp/specagent-initial-data.sql | Out-Null
    Invoke-SpecAgentCompose exec -T postgres rm /tmp/specagent-schema.sql /tmp/specagent-initial-data.sql
}
$files = @{
    'store-schema' = 'mcp-server\src\main\resources\db\specagent.sql'
    'store-seed' = 'resources\database\specagent_seed.sql'
}
if ($RetrievalMode -eq 'PgHybrid') {
    $files['store-keyword'] = 'resources\database\upgrades\specagent\pg-keyword.sql'
}
foreach ($key in $files.Keys) {
    $remote = "/tmp/$key.sql"
    Invoke-SpecAgentCompose cp (Join-Path $RepoDir $files[$key]) "postgres:$remote"
    Invoke-SpecAgentCompose @dbArgs --single-transaction -f $remote | Out-Null
    Invoke-SpecAgentCompose exec -T postgres rm $remote
}
# The seed writes SQL directly, so invalidate the same cache as skill management.
Invoke-SpecAgentCompose exec -T redis redis-cli -e DEL 'ragent:agent:enabled-skills:v1' | Out-Null
& (Join-Path $SetupDir 'Import-StoreCatalog.ps1')
Invoke-SpecAgentCompose @dbArgs -c "SELECT extversion AS pgvector_version FROM pg_extension WHERE extname='vector';"
