# Setting up a new server, step by step

Every command for a new AWS EC2 server with Docker and a GitHub Actions runner, in the right order.
Steps 1 to 5 get a server ready for Tablecell. Step 6 is only for other projects.

The accounts, the GitHub secrets and the domain name are in [aws.md](aws.md).

## 1. Launch the instance

In the AWS console, in the region of your image store, open **EC2 > Launch instance**:

| Setting | Choose | Why |
| --- | --- | --- |
| System | Ubuntu Server 24.04 LTS, 64-bit (x86) | The tests run on the same version |
| Instance type | `c6a.xlarge`: 4 vCPU, 8 GiB | `t2.large` costs more in Mumbai, and can use only [30% of its 2 vCPUs](https://docs.aws.amazon.com/AWSEC2/latest/UserGuide/burstable-credits-baseline-concepts.html) all the time |
| Key pair | Create a new one | Keep the file safe. AWS shows it only once. |
| Public IP | Enable | |
| Storage | 30 GiB, gp3 | With 8 GiB, the deployment stops with "no space left on device" |

The firewall (security group):

| Port | Open to | For |
| --- | --- | --- |
| 22 | **My IP** | SSH |
| 80 | Everyone | HTTP, and the certificate |
| 443 | Everyone | HTTPS |

Do not open port 3000 or 8000. Visitors reach everything through 80 and 443. A phone number with your
own SIP server needs [more ports](aws.md#2-the-ports).

Then open **Elastic IPs**, allocate one, and associate it with the instance. Point your domain name at
it. Without it, the address changes every time you stop the server.

**Costs:** on 2 January 2027, a `c6a.xlarge` in Mumbai was $0.0935 an hour and the disk $2.74 a month,
so about $71 for a month without a stop. The public address costs a little more. Stop the instance when
you do not need it.

## 2. Update Ubuntu

Connect to the server:

```bash
ssh -i your-key.pem ubuntu@YOUR_SERVER_ADDRESS
```

```bash
sudo apt update
sudo apt upgrade -y
sudo apt install -y curl unzip git
```

If it says that a restart is required, run `sudo reboot` and connect again.

## 3. Install Docker and Docker Compose

```bash
sudo apt install -y docker.io docker-compose-v2
sudo systemctl enable --now docker
sudo usermod -aG docker ubuntu
```

`docker-compose-v2` is a package of its own. Without it, the deployment stops with
`docker: unknown command: docker compose`.

On a new server, also keep the logs from filling the disk:

```bash
echo '{"log-driver": "local", "log-opts": {"max-size": "20m", "max-file": "3"}}' | sudo tee /etc/docker/daemon.json
sudo systemctl restart docker
```

**Sign out and connect again**, so that you may use Docker without `sudo`. Then check it:

```bash
docker --version
docker compose version
docker run --rm hello-world
df -h /      # about 29G in all
free -h      # about 7.6Gi in all
```

[setup.sh](../deploy/aws/setup.sh) does this step with one command, with the packages from Docker itself.
Use one of the two ways, not both.

## 4. Install the GitHub Actions runner

> [!WARNING]
> This repository is public. First do what stands under [Protect the server](aws.md#protect-the-server),
> or a stranger's pull request could run commands on your server.

On GitHub, open the repository, then **Settings > Actions > Runners > New self-hosted runner**. Choose
**Linux** and **x64**. Copy the download address and the token from that page:

```bash
mkdir -p ~/actions-runner && cd ~/actions-runner
curl -o actions-runner-linux-x64.tar.gz -L YOUR_GITHUB_RUNNER_DOWNLOAD_URL
tar xzf actions-runner-linux-x64.tar.gz
./config.sh --url https://github.com/DevoUmair/table-cell --unattended \
  --labels table-cell-ec2 --token YOUR_GITHUB_RUNNER_TOKEN
```

**Do not forget the label.** The workflow looks for `table-cell-ec2`. Without it, the deployment waits
and never starts.

Install the runner as a service, so that it also starts after a restart of the server:

```bash
sudo ./svc.sh install
sudo ./svc.sh start
sudo ./svc.sh status
```

The page **Runners** now shows it as **Idle**. To see its messages while you look for a problem, stop the
service with `sudo ./svc.sh stop`, and run `./run.sh` instead. `Ctrl + C` ends it.

**If you had another server before,** remove its runner on the page **Runners** and stop the old instance.
With the same label, GitHub may send the deployment there. Terminate the old one only when the new one
works: that normally deletes its disk, with every booking.

## 5. Deploy

Press **Actions > CI/CD > Run workflow**. After a failed deployment, open the run and press
**Re-run jobs > Re-run failed jobs**.

The workflow signs in to Amazon ECR, gets the images, saves the database and starts everything. So on
this server you need no AWS CLI, no `aws configure` and no `docker run`. The AWS key stays in the GitHub
secrets.

Check the result on the server:

```bash
cd ~/tablecell-live
docker compose ps                         # every service is "running" or "healthy"
docker compose exec api tablecall check   # the keys, the database, the voice and the models
```

## 6. For other projects: the AWS CLI and ECR by hand

Tablecell does not need this step. It is for a project that starts one container without such a workflow.

Install the AWS CLI:

```bash
curl "https://awscli.amazonaws.com/awscli-exe-linux-x86_64.zip" -o awscliv2.zip
unzip -q awscliv2.zip
sudo ./aws/install
rm -rf aws awscliv2.zip
aws --version
```

Give the server access to AWS. The safe way is an **IAM role**: attach one with the policy
`AmazonEC2ContainerRegistryReadOnly` to the instance, and no key is stored on the server. The other way
is `aws configure`, which asks for an access key and saves it on the disk. Then check it:

```bash
aws sts get-caller-identity
```

Sign in to ECR, get an image and start it:

```bash
REGISTRY=YOUR_AWS_ACCOUNT_ID.dkr.ecr.ap-south-1.amazonaws.com
aws ecr get-login-password --region ap-south-1 | docker login --username AWS --password-stdin $REGISTRY
docker pull $REGISTRY/YOUR_REPOSITORY:latest
docker run -d --name my-app --restart unless-stopped -p 80:3000 $REGISTRY/YOUR_REPOSITORY:latest
```

Change `3000` to the port inside your container. Port 80 can belong to only one program, so this does not
work next to Tablecell. Give each project its own ECR repository, its own runner label and, if it is
large, its own server.

## Check everything

```bash
lsb_release -a                       # Ubuntu 24.04
docker --version
docker compose version
sudo systemctl status docker --no-pager
git --version
cd ~/actions-runner && sudo ./svc.sh status
docker ps                            # the running containers
```

## When a deployment fails

| Message | What to do |
| --- | --- |
| `docker: unknown command: docker compose` | `sudo apt install -y docker-compose-v2`, then re-run the failed job |
| `The runner cannot use Docker`, and Compose is there | `sudo usermod -aG docker ubuntu`, then `cd ~/actions-runner && sudo ./svc.sh stop && sudo ./svc.sh start` |
| `no space left on device` | `df -h /`. Make the volume larger in AWS first: **EC2 > Volumes > Modify volume**. Then run `lsblk`, and `growpart` and `resize2fs` for the disk that it shows. `NOCHANGE` from `growpart` means that the volume in AWS is still the old size. |
| `The server has less than 4 GB of memory` | Stop the instance and change its type to `c6a.xlarge` |
| The job waits and does not start | The server is off, or the runner has no label `table-cell-ec2` |
| A secret is missing | Add it under **Settings > Environments > production**, then re-run |
