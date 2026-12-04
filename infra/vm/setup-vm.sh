#!/usr/bin/env bash
# Création de la VM du projet (à lancer depuis le Mac). Rejouable : chaque étape est idempotente.
#   - Ubuntu 24.04, 4 vCPU, 8 Go de RAM, 30 Go de disque (Multipass)
#   - k3s : Kubernetes léger (cluster mono-nœud)
#   - Docker : pour Jenkins et SonarQube (docker compose)
set -euo pipefail

VM=${VM_NAME:-mobility}

multipass info "$VM" >/dev/null 2>&1 || multipass launch 24.04 --name "$VM" --cpus 4 --memory 8G --disk 30G

multipass exec "$VM" -- bash -c '
  set -e
  command -v k3s >/dev/null || curl -sfL https://get.k3s.io | sh -s - --write-kubeconfig-mode 644
  command -v docker >/dev/null || { curl -fsSL https://get.docker.com | sudo sh; sudo usermod -aG docker ubuntu; }
  # SonarQube (Elasticsearch) exige cette limite système
  echo "vm.max_map_count=524288" | sudo tee /etc/sysctl.d/99-sonarqube.conf >/dev/null
  sudo sysctl --system >/dev/null
'

multipass exec "$VM" -- kubectl get nodes
echo "VM prête : $(multipass info "$VM" | awk "/IPv4/ {print \$2}")"
