# Fixed-rate load test through Envoy. Run from the project folder, in PowerShell.
#   .\scripts\loadgen.ps1 -Interface http -Rate 20 -Duration 60
#   .\scripts\loadgen.ps1 -Interface grpc -Rate 20 -Duration 60
param(
    [ValidateSet("http", "grpc")][string]$Interface = "http",
    [double]$Rate = 20,
    [int]$Duration = 60
)
docker build -q -t qr-loadgen -f clients/Dockerfile.loadgen clients | Out-Null   # fast after the first time
docker run --rm `
    -e QR_BASE_URL=http://host.docker.internal:5000 `
    -e GRPC_TARGET=host.docker.internal:50051 `
    -e PYTHONPATH=/grpc `
    -v "${PWD}/clients:/clients" -v "${PWD}/services/grpc-service:/grpc" -w /clients `
    qr-loadgen python -u loadgen.py --interface $Interface --rate $Rate --duration $Duration
