# Deploy the FindAgain demo on Oracle Ampere A1

The Compose stack serves six synthetic documents with React, one FastAPI worker, and Qwen 2.5 0.5B through Ollama. Semantic search is initially selected. The private application keeps its separate entry point and file library.

## 1. Create the VM and network rules

In the OCI Console, open **Compute → Instances → Create instance**. Choose **Canonical Ubuntu 24.04**, the **aarch64** platform image, and **VM.Standard.A1.Flex**. Set **2 OCPUs**, **12 GB RAM**, and a **50 GB or larger boot volume**. Select a public subnet that routes IPv4 traffic to an enabled Internet Gateway. Enable a public IPv4 address and paste your SSH public key. OCI capacity and quota depend on the region and availability domain. [OCI Arm compute](https://docs.oracle.com/en-us/iaas/Content/Compute/References/arm.htm)

In the same VCN, create a dedicated network security group and attach it to the instance's primary VNIC. Add stateful ingress rules for TCP 80 and 443 from `0.0.0.0/0`, and TCP 22 from your administration IP as a `/32`. Leave egress available for DNS, repositories, model downloads, and certificate issuance. Review the subnet security lists as well. Their allow rules are additive with the security group, so remove broad SSH or unrelated ingress from the dedicated subnet. [OCI network security groups](https://docs.oracle.com/en-us/iaas/Content/Network/Concepts/networksecuritygroups.htm)

For an existing public subnet and configured OCI CLI, the following also creates the NSG and launches the instance. Set the IDs and image from your region. The subnet must allow public IP assignment.

```bash
export OCI_COMPARTMENT_ID='ocid1.compartment.oc1..replace'
export OCI_VCN_ID='ocid1.vcn.oc1..replace'
export OCI_SUBNET_ID='ocid1.subnet.oc1..replace'
export OCI_IMAGE_ID='ocid1.image.oc1..replace'
export OCI_AD='replace-with-availability-domain'
export ADMIN_CIDR='203.0.113.10/32'
export SSH_PUBLIC_KEY="$HOME/.ssh/id_ed25519.pub"

nsg_id=$(oci network nsg create --compartment-id "$OCI_COMPARTMENT_ID" \
  --vcn-id "$OCI_VCN_ID" --display-name findagain-demo --query 'data.id' --raw-output)

oci network nsg rules add --nsg-id "$nsg_id" --security-rules "[
  {\"direction\":\"INGRESS\",\"protocol\":\"6\",\"source\":\"$ADMIN_CIDR\",\"tcpOptions\":{\"destinationPortRange\":{\"min\":22,\"max\":22}}},
  {\"direction\":\"INGRESS\",\"protocol\":\"6\",\"source\":\"0.0.0.0/0\",\"tcpOptions\":{\"destinationPortRange\":{\"min\":80,\"max\":80}}},
  {\"direction\":\"INGRESS\",\"protocol\":\"6\",\"source\":\"0.0.0.0/0\",\"tcpOptions\":{\"destinationPortRange\":{\"min\":443,\"max\":443}}},
  {\"direction\":\"EGRESS\",\"protocol\":\"all\",\"destination\":\"0.0.0.0/0\"}
]"

instance_id=$(oci compute instance launch --compartment-id "$OCI_COMPARTMENT_ID" \
  --availability-domain "$OCI_AD" --display-name findagain-demo \
  --shape VM.Standard.A1.Flex --shape-config '{"ocpus":2,"memoryInGBs":12}' \
  --image-id "$OCI_IMAGE_ID" --boot-volume-size-in-gbs 50 --subnet-id "$OCI_SUBNET_ID" \
  --assign-public-ip true --nsg-ids "[\"$nsg_id\"]" --ssh-authorized-keys-file "$SSH_PUBLIC_KEY" \
  --wait-for-state RUNNING --query 'data.id' --raw-output)

oci compute instance list-vnics --instance-id "$instance_id" \
  --query 'data[0]."public-ip"' --raw-output
```

[OCI CLI instance launch reference](https://docs.oracle.com/en-us/iaas/tools/oci-cli/latest/oci_cli_docs/cmdref/compute/instance/launch.html)

Point a DNS **A** record, such as `findagain.example.org`, at the public IPv4 address. Use an address that remains stable across instance replacements if the deployment needs one. Add an AAAA record only if public IPv6 and its equivalent firewall rules are configured.

## 2. Prepare Ubuntu

```bash
ssh ubuntu@YOUR_PUBLIC_IP
test "$(uname -m)" = aarch64
nproc
free -h

sudo apt-get update
sudo apt-get install -y ca-certificates curl git iptables

# Preserve the Ubuntu image's existing rules and add the web ports before its reject rule.
for port in 80 443; do
  sudo iptables -C INPUT -p tcp --dport "$port" -j ACCEPT 2>/dev/null ||
    sudo iptables -I INPUT 1 -p tcp --dport "$port" -j ACCEPT
done
sudo env DEBIAN_FRONTEND=noninteractive apt-get install -y iptables-persistent
sudo netfilter-persistent save

sudo install -m 0755 -d /etc/apt/keyrings
sudo curl -fsSLo /etc/apt/keyrings/docker.asc https://download.docker.com/linux/ubuntu/gpg
sudo chmod a+r /etc/apt/keyrings/docker.asc
. /etc/os-release
sudo tee /etc/apt/sources.list.d/docker.sources >/dev/null <<DOCKER
Types: deb
URIs: https://download.docker.com/linux/ubuntu
Suites: ${UBUNTU_CODENAME:-$VERSION_CODENAME}
Components: stable
Architectures: $(dpkg --print-architecture)
Signed-By: /etc/apt/keyrings/docker.asc
DOCKER
sudo apt-get update
sudo apt-get install -y docker-ce docker-ce-cli containerd.io docker-buildx-plugin docker-compose-plugin
sudo systemctl enable --now docker
sudo docker version
sudo docker compose version
```

Save the guest firewall rules before installing Docker. Docker manages the forwarding rules for published ports and can bypass host input rules. The OCI rules provide the external boundary. Only Caddy publishes ports in this Compose project. [Docker on Ubuntu](https://docs.docker.com/engine/install/ubuntu/) · [Docker packet filtering](https://docs.docker.com/engine/network/packet-filtering-firewalls/)

## 3. Deploy and check HTTPS

From a workstation with the validated FindAgain commit checked out, transfer the tracked release files. The VM does not need GitHub credentials.

```bash
git archive HEAD | ssh ubuntu@YOUR_PUBLIC_IP 'mkdir -p ~/FindAgain && tar -xf - -C ~/FindAgain'
```

On the VM:

```bash
cd FindAgain
cat > .env <<'ENV'
FINDAGAIN_DOMAIN=findagain.example.org
FINDAGAIN_ACME_EMAIL=operator@example.org
ENV
chmod 600 .env
# Replace both example values before continuing.
nano .env

sudo docker compose config --quiet
sudo docker compose build --pull app
time sudo docker compose up --wait --wait-timeout 900
sudo docker compose ps --all
sudo docker compose logs --tail=80 gateway app ollama pull-model

domain=$(sed -n 's/^FINDAGAIN_DOMAIN=//p' .env)
curl --fail --silent --show-error "https://$domain/healthz"
curl --fail --silent --show-error "https://$domain/api/config"
curl --fail --silent --show-error --get "https://$domain/api/search" \
  --data-urlencode 'q=Where do I return borrowed gear?'
sudo docker compose exec -T app python -c 'import platform, torch, pymupdf; print(platform.machine(), torch.__version__, pymupdf.VersionBind, torch.cuda.is_available())'
sudo docker compose exec -T app tesseract --list-langs
sudo ss -lntp
```

From another network, confirm HTTP redirects to HTTPS, SSH follows the OCI allowlist, and ports 8000 and 11434 are unreachable. Verify the browser opens the public certificate and links an Answer citation to an underline in the PDF. [Caddy automatic HTTPS](https://caddyserver.com/docs/automatic-https)

The app initializes its versioned SQLite catalog and precomputes embeddings in `demo-catalog`. MiniLM, the reranker, and the NLI verifier are cached in `embedding-models`. Ollama pulls Qwen into `ollama-models`. Caddy retains certificate state in its own volumes. An unchanged release reuses the catalog and models on restart. The serving process runs the Hugging Face models in offline mode. To require an offline app bootstrap after setup, add `FINDAGAIN_SETUP_OFFLINE=1` to `.env`. Ollama remains on Docker networking with no published port.

The demo allows up to 45 API calls per IP, 90 API calls globally, and four answer calls globally per minute. It admits one inference or page render at a time. Caddy overwrites client forwarding information, bounds header, body, and upstream wait times, and strips request fields from error logs. API access logs are disabled. Container health checks report readiness, and Docker restarts long-running services when their processes exit. An unhealthy process that remains running requires operator intervention. Keep this stack on a dedicated VM or Docker host with only trusted workloads and no private FindAgain files or volumes.

## 4. Measure and operate

```bash
sudo env PATH="$PATH" python3 deploy/benchmark.py "https://$domain" \
  --restart --concurrency 10 --output /tmp/findagain-ampere.json
```

Run the restart benchmark during a maintenance window. It verifies HTTPS, service isolation, OCR retrieval, Qwen output, and citation highlighting. It records cold process restart with warm disk caches, first-query times, a concurrent semantic burst, and the summed container working set and CPU as reported by Docker. Report accepted and throttled requests separately. Record the first `compose up` timing separately for a fresh install, which includes model downloads. For upgrades, rebuild and run `sudo docker compose up --wait` from the new checkout. Keep the named volumes when stopping or replacing containers.

## Compatibility evidence

- CPython 3.12 dependencies were resolved for Linux aarch64 and x86-64. The ARM64 wheel set includes the CPU build of PyTorch and binary wheels for PyMuPDF, NumPy, SciPy, scikit-learn, tokenizers, safetensors, and Pydantic Core.
- The Debian base provides ARM64 Tesseract and English data. The model weights use the same architecture-independent formats for MiniLM, the cross-encoder, and the NLI verifier. The Python stack still needs an on-host inference check on Ampere. [Debian Tesseract](https://packages.debian.org/bookworm/tesseract-ocr) · [PyTorch CPU wheels](https://download.pytorch.org/whl/cpu/torch/)
- The pinned Python, Node, Caddy, and Ollama image indexes include Linux ARM64 manifests. [Ollama Docker guide](https://docs.ollama.com/docker)

## Measured local deployment

The full stack was built and tested on an x86-64 Intel Core i5-1135G7 workstation with eight logical CPUs. An initial startup with empty model volumes and images already present took 203 s, including downloads and preparation. The final patched image was tested after a restart with persistent caches and offline Hugging Face bootstrap.

| Measurement | Local result |
|---|---:|
| Cached restart to HTTPS readiness | 37.17 s |
| First semantic query | 517.81 ms |
| First Qwen answer with evidence checks | 9.45 s |
| 10 simultaneous semantic requests | 1 accepted in 20.32 ms, 9 throttled |
| Peak summed container working set | 1,354.8 MiB |
| Peak summed CPU | 412% of a single core |

The [raw benchmark record](../evaluation/results/deployment-amd64.json) samples the app, Ollama, and gateway together. The initial and restart measurements include health-check delays and workstation load. The one accepted burst request provides a latency observation for that request. The smoke test also checked the private Ollama and app ports, the read-only API, OCR retrieval, all retrieval modes, and the PDF underline.

All 53 pinned ARM64 or universal wheels downloaded successfully, and the 13 architecture-specific wheels contained AArch64 shared libraries. OCI provisioning, native execution, public certificate issuance, and performance on the 2-OCPU Ampere A1 still require verification on the target VM.
