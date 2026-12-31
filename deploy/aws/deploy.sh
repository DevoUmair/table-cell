#!/usr/bin/env bash
# Puts one commit on the server and starts it. GitHub Actions sends this file to the server when all
# tests have passed (.github/workflows/ci-cd.yml). By hand:  sudo bash deploy/aws/deploy.sh
#
# On a new server, it also installs Docker and gets the code. Then it stops, because only you have
# the keys for .env. Its output can be public, so it prints no keys and no app logs.
set -euo pipefail

stop() {
  echo "STOPPED: $*" >&2
  exit 1
}

build_and_start() {
  # The old version goes on running while the new one is built. Then this waits for the health
  # checks. The agent first finishes a call that is in progress.
  docker compose build --quiet && docker compose up --detach --wait --wait-timeout 1200
}

# One function, so that bash has read all of it before git replaces this file.
main() {
  local commit=${COMMIT:-origin/main} owner=${SUDO_USER:-ubuntu} backups=/var/backups/tablecell
  local folder running before missing
  export HOME=${HOME:-/root}
  cd /

  grep -q '^ID=ubuntu' /etc/os-release || stop "this server does not run Ubuntu."
  (($(awk '/^MemTotal/ {print int($2 / 1024)}' /proc/meminfo) > 3500)) ||
    stop "this server has less than 4 GB of memory. Speech needs 4 GB, better 8 GB."

  # A Tablecell that is there already keeps its folder, its .env and its extra compose files.
  folder=$(getent passwd "$owner" | cut -d: -f6)/tablecell
  if command -v docker > /dev/null; then
    running=$(docker ps --all --quiet --filter label=com.docker.compose.project=tablecall \
      --filter label=com.docker.compose.service=api | sed -n 1p)
    if [[ -n $running ]]; then
      folder=$(label "$running" working_dir)
      COMPOSE_FILE=$(label "$running" config_files | tr , :)
      export COMPOSE_FILE
    fi
  fi

  if [[ ! -d $folder/.git ]]; then
    sudo -u "$owner" -H git clone --quiet https://github.com/DevoUmair/table-cell.git "$folder"
  fi
  cd "$folder"
  owner=$(stat -c %U .)

  command -v docker > /dev/null || SUDO_USER=$owner bash deploy/aws/setup.sh
  if [[ ! -e .env ]]; then
    sudo -u "$owner" -H python3 scripts/make_env.py
    chmod 600 .env
  fi
  missing=$(awk -F= '
    /^(LIVEKIT_API_KEY|LIVEKIT_API_SECRET|LLM_API_KEY)=[[:space:]]*$/ ||
    /^(STAFF_PASSWORD|SESSION_SECRET|POSTGRES_PASSWORD)=[[:space:]]*$/ ||
    /^LIVEKIT_URL=(wss:\/\/your-project.*)?$/ { printf "%s ", $1 }' .env)
  [[ -z $missing ]] || stop "fill in these lines of $folder/.env, then run this again: $missing"

  if [[ -n $(docker compose ps --quiet --status running db) ]]; then
    install -d -m 700 "$backups"
    docker compose exec -T db pg_dump -U tablecall tablecall < /dev/null |
      gzip > "$backups/$(date +%Y-%m-%d-%H%M%S).sql.gz"
    # The newest seven stay.
    find "$backups" -name '*.sql.gz' | sort -r | tail -n +8 | xargs -r rm --
  fi

  # From here on, a failure goes back to the version that runs now.
  before=$(sudo -u "$owner" -H git rev-parse HEAD)
  sudo -u "$owner" -H git fetch --quiet origin
  # This refuses to replace a file that you have edited on the server.
  sudo -u "$owner" -H git merge --quiet --ff-only "$commit"
  if ! build_and_start; then
    docker compose ps --all --format 'table {{.Service}}\t{{.Status}}'
    if [[ $before != "$(sudo -u "$owner" -H git rev-parse HEAD)" ]]; then
      echo "The new version does not start. Going back to ${before:0:7}."
      sudo -u "$owner" -H git reset --quiet --keep "$before"
      build_and_start || echo "The old version does not start either."
    fi
    stop "the new version did not start. On the server, look at: docker compose logs"
  fi

  docker image prune --force > /dev/null
  docker compose ps --format 'table {{.Service}}\t{{.Status}}'
  echo "Commit $(sudo -u "$owner" -H git rev-parse --short HEAD) is running."
}

label() {
  docker inspect --format "{{ index .Config.Labels \"com.docker.compose.project.$2\" }}" "$1"
}

main
exit
