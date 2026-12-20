#!/usr/bin/env bash
# Run from an authenticated AWS CLI in the same Region as the stack.
set -euo pipefail
stack="${1:?Usage: bash aws/verify_deployment.sh STACK_NAME [EVIDENCE_DIRECTORY]}"
out="${2:-evidence/aws}"
mkdir -p "$out"
aws cloudformation describe-stacks --stack-name "$stack" \
  --query 'Stacks[0].{Name:StackName,Status:StackStatus,Created:CreationTime,Outputs:Outputs}' \
  --output json > "$out/cloudformation.json"
host="$(aws cloudformation describe-stacks --stack-name "$stack" \
  --query "Stacks[0].Outputs[?OutputKey=='InstanceId'].OutputValue | [0]" --output text)"
[[ "$host" =~ ^i-[0-9a-f]+$ ]] || { echo "Stack is missing a valid InstanceId output" >&2; exit 1; }
aws ssm describe-instance-information --filters "Key=InstanceIds,Values=$host" \
  --query 'InstanceInformationList[].{InstanceId:InstanceId,PingStatus:PingStatus,PlatformName:PlatformName}' \
  --output json > "$out/ssm_status.json"
cat > "$out/check-parameters.json" <<'JSON'
{
  "commands": [
    "set -eu",
    "cd /opt/uber/nyc-uber-rideshare-intelligence",
    "docker compose ps -a",
    "test \"$(docker inspect -f '{{.State.ExitCode}}' $(docker compose ps -aq etl))\" = 0",
    "curl -fsS --max-time 15 http://127.0.0.1:8501/_stcore/health",
    "docker compose exec -T app python -m pytest -q",
    "docker compose exec -T app python -m src.rag --question 'What does driver_pay include and exclude?'",
    "docker compose exec -T app env TEST_LIVE_BACKENDS=1 python -m pytest -q tests/test_operational.py"
  ]
}
JSON
id="$(aws ssm send-command --instance-ids "$host" --document-name AWS-RunShellScript \
  --parameters "file://$out/check-parameters.json" --query 'Command.CommandId' --output text)"
if ! aws ssm wait command-executed --command-id "$id" --instance-id "$host"; then
  aws ssm get-command-invocation --command-id "$id" --instance-id "$host" --output json > "$out/runtime.json"
  echo "AWS verification did not complete successfully. See $out/runtime.json" >&2
  exit 1
fi
aws ssm get-command-invocation --command-id "$id" --instance-id "$host" --output json > "$out/runtime.json"
aws ssm get-command-invocation --command-id "$id" --instance-id "$host" \
  --query 'StandardOutputContent' --output text > "$out/runtime.txt"
printf 'Saved AWS stack, SSM and runtime evidence in %s\n' "$out"
