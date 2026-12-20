# AWS deployment and verification

## Verified EC2 route

The December 4, 2026 run used a manually created Amazon Linux 2023 x86_64 EC2
instance in us-east-1, type t3.large, with an 80 GiB root volume. It used no
instance IAM role. Docker Compose ran MySQL, MongoDB, ETL, Streamlit and optional
Ollama. The application was accessed through SSH port forwarding. This is the
tested deployment; CloudFormation/SSM is a separate optional route.

1. Create an EC2 instance with the above settings.
   Use a public subnet with a route to an Internet gateway and a public IPv4
   address. Allow TCP 22 from your own public IP in the security group. Keep the
   key pair private. The app/database ports do not need public inbound rules.
2. Connect with SSH port forwarding. Substitute the current instance address and
   your own key path; a stopped/restarted instance may have a new IP.

```powershell
ssh -i "C:\path\your-key.pem" -L 8501:127.0.0.1:8501 ec2-user@EC2_PUBLIC_IP
```

3. In the EC2 shell, install Docker, Compose and Git and clone the repository:

```bash
sudo dnf install -y docker git python3
sudo systemctl enable --now docker
sudo mkdir -p /usr/local/lib/docker/cli-plugins
sudo curl -fL https://github.com/docker/compose/releases/download/v2.32.4/docker-compose-linux-x86_64 \
  -o /usr/local/lib/docker/cli-plugins/docker-compose
sudo chmod +x /usr/local/lib/docker/cli-plugins/docker-compose
cd ~
git clone https://github.com/sohaib972/nyc-uber-rideshare-intelligence.git
cd ~/nyc-uber-rideshare-intelligence
```

4. Create four independent passwords. This creates `.env` only if it does not
   already exist; rerunning must not replace passwords for existing volumes.

```bash
python3 - <<'PY'
import os
import secrets
keys = ('MYSQL_PASSWORD', 'MONGO_PASSWORD', 'APP_MYSQL_PASSWORD', 'APP_MONGO_PASSWORD')
fd = os.open('.env', os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
with os.fdopen(fd, 'w') as stream:
    stream.write(''.join(f'{key}={secrets.token_hex(24)}\n' for key in keys))
PY
sudo docker compose up -d --build
sudo docker compose logs --tail=80 etl app
sudo docker compose ps -a
curl -fsS http://127.0.0.1:8501/_stcore/health
```

ETL should exit with code 0; app should remain running; the databases should be
healthy; health should return `ok`. Open `http://localhost:8501` on the computer
with the SSH tunnel. In Data & systems, confirm the live MySQL/MongoDB label.
Leave the tunnel running while using the app.

5. Enable local generation and demonstrate a cited answer:

```bash
sudo docker compose --profile llm up -d ollama
sudo docker compose exec ollama ollama pull qwen2.5:3b
```

Select local mode and ask `What does wav_request_flag mean?`. The field means a
passenger request, not confirmation that a WAV completed the trip. Inspect the
cited dictionary excerpt. Driver-pay questions are answered from the retrieved dictionary chunk and the
generated sentence is checked against the driver_pay definition (src/grounding.py).

## Save application evidence

```bash
mkdir -p evidence/aws
date -u > evidence/aws/deployment-time.txt
sudo docker compose ps -a > evidence/aws/containers.txt
curl -fsS http://127.0.0.1:8501/_stcore/health > evidence/aws/health.txt
set -o pipefail
sudo docker compose exec -T app env TEST_LIVE_BACKENDS=1 python -m pytest -q \
  --junitxml=/project/build/aws-tests-rag-fixed.xml \
  2>&1 | tee evidence/aws/tests-rag-fixed.txt
cp build/aws-tests-rag-fixed.xml evidence/aws/
sudo docker compose logs --no-color etl app > evidence/aws/application.log 2>&1
```

Save screenshots of the EC2 instance, dashboard, live backend panel and cited
local answer. The final December 4 JUnit report in evidence/aws/notice-fix/ records 50 passes and no skips. Earlier 35-test and 42-test records remain as dated history.
Keep the source files with the report; a screenshot alone is not the full evidence.

## HDFS and full-input Spark

This uses the same host, one NameNode, one DataNode and Spark local[2]. Stop Ollama
while running the batch job on the 8 GiB host. The sample job creates a separate
validation warehouse and does not replace the app's warehouse.

```bash
sudo docker compose stop ollama
python3 bigdata/run.py setup
python3 -u bigdata/run.py sample
```

After the sample run passes, start the full scan once:

```bash
nohup python3 -u bigdata/run.py full > evidence/hdfs/full-console.log 2>&1 < /dev/null &
tail -n 40 evidence/hdfs/full-console.log
```

Each run writes a dated `evidence/hdfs/<run-id>/run_status.json`. Only `passed`
means all checks completed. Full mode downloads both original monthly files and
performs quality checks and zone-hour aggregation from HDFS. It writes only the
zone-hour rollup to HDFS, copies it to build/full_zone_hour/ and rebuilds the
warehouse, which loads it as fact_zone_hour_full (checked against Spark's totals).
Restart the app afterwards (sudo docker compose restart app) to see the
"Full two months" data scope. Trip-level rows (fact_trip) remain the 1% sample.

After the full run finishes, archive evidence and resume generation:

```bash
tar -czf ~/uber-nyc-aws-evidence-final.tar.gz evidence/aws evidence/hdfs
sudo docker compose -p uber-bigdata -f bigdata/compose.yaml stop datanode namenode
sudo docker compose --profile llm up -d ollama
```

## Local, AWS and production differences

Python-only operation can use offline files. The AWS app uses live MySQL/MongoDB
read-only users, Linux containers, persistent Docker volumes and an SSH tunnel.
The analytical data is still the sample, with DuckDB and Chroma on the EC2 disk.
This is a single-host deployment without high availability, public user
authentication, managed backups or a tested multi-host Spark cluster. Cloud data
must be exported before terminating an instance or deleting its volumes.

The supplied `cloudformation.yaml`, `emr_steps.json` and `verify_deployment.sh`
are optional configurations for accounts authorized to use IAM, CloudFormation,
SSM and EMR. They were not used by the verified manual deployment. Bedrock is also
optional and untested. An extended production system could use RDS, a separately
tested managed MongoDB service, EMR/S3, secrets management and authenticated TLS
access; these services are not represented as deployed components.

Preserve evidence before terminating the instance. Stop unused EC2 resources after
demonstrations. Do not delete named volumes as part of a routine restart.
