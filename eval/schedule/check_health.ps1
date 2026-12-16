# 一键健康检查（明早故障排查用）
# 用法：.\eval\schedule\check_health.ps1
# 退出码：0=全部健康；1=有服务异常（会打印具体哪个）

$failed = @()

$checks = @(
    @{ Name = 'mysql(13307)';        Type = 'tcp';  Port = 13307 },
    @{ Name = 'elasticsearch(9200)'; Type = 'http'; Url = 'http://localhost:9200/' },
    @{ Name = 'qdrant(6333)';        Type = 'http'; Url = 'http://localhost:6333/collections' },
    @{ Name = 'tei(8081)';           Type = 'http'; Url = 'http://localhost:8081/info' }
)

foreach ($c in $checks) {
    if ($c.Type -eq 'tcp') {
        $ok = (Test-NetConnection -ComputerName 127.0.0.1 -Port $c.Port -InformationLevel Quiet -WarningAction SilentlyContinue)
        $detail = ('tcp {0}' -f $c.Port)
    }
    else {
        try {
            $resp = Invoke-WebRequest -Uri $c.Url -TimeoutSec 5 -UseBasicParsing -ErrorAction Stop
            $ok = ($resp.StatusCode -eq 200)
            $detail = ('http {0}' -f $resp.StatusCode)
        }
        catch {
            $ok = $false
            $detail = $_.Exception.Message
        }
    }

    if ($ok) {
        Write-Host ('[OK]   {0,-22} {1}' -f $c.Name, $detail) -ForegroundColor Green
    }
    else {
        Write-Host ('[FAIL] {0,-22} {1}' -f $c.Name, $detail) -ForegroundColor Red
        $failed += $c.Name
    }
}

if ($failed.Count -eq 0) {
    Write-Host 'All services healthy'
    exit 0
}

Write-Host ('服务异常：{0}' -f ($failed -join ', ')) -ForegroundColor Red
exit 1
