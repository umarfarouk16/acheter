# Acheter

An electronics shop built as five Python microservices and deployed to AWS with Terraform and GitHub Actions. A pull request is tested and scanned, its images are built once and signed, and the same images are deployed to a live environment that has to pass a real test purchase.

![The Acheter shop running on AWS](docs/images/shop.jpg)

[![Checks](https://github.com/umarfarouk16/acheter/actions/workflows/checks.yml/badge.svg)](https://github.com/umarfarouk16/acheter/actions/workflows/checks.yml)
[![Images](https://github.com/umarfarouk16/acheter/actions/workflows/images.yml/badge.svg)](https://github.com/umarfarouk16/acheter/actions/workflows/images.yml)
[![Dev](https://github.com/umarfarouk16/acheter/actions/workflows/dev.yml/badge.svg)](https://github.com/umarfarouk16/acheter/actions/workflows/dev.yml)

**At a glance**

- **Five services** on ECS Fargate, each with its own database, talking over a private network
- **Around 210 AWS resources** for one environment, all created by Terraform
- **No stored AWS keys:** GitHub signs in with OIDC and uses a separate, limited role for each job
- **More than 500 automated checks** on every pull request, plus four security scanners
- **Cost control:** environments are built when needed, and a nightly job removes them

> The live site is not always on. It runs on a small AWS credit, so I start it for demos. You can [run the whole shop on your computer](#run-it-on-your-computer) with one command.

## Architecture

![AWS architecture](docs/aws-architecture.png)

| Tier | What runs there |
|---|---|
| **Web** | Route 53, CloudFront, a WAF firewall and an Application Load Balancer |
| **App** | Five ECS Fargate services in private subnets, connected with ECS Service Connect |
| **Data** | RDS MySQL and a Redis-compatible cache in isolated subnets, with uploads and CSS in S3 |

| Service | Job |
|---|---|
| **store** | Shop, checkout and admin pages |
| **payments** | Approves, declines and refunds payments (simulated, with test cards) |
| **orders** | Order history and tracking |
| **warehouse** | Stock and shipping |
| **notify** | Sends order emails from an SQS queue through Amazon SES |

The prod cluster on AWS, with two copies of each service in separate zones:

![Prod ECS cluster with five active services and ten running tasks](docs/images/ecs-cluster.jpg)

The reasons behind the design, with its costs, are in [docs/aws-architecture.md](docs/aws-architecture.md).

## Pipeline

![CI/CD pipeline](docs/cicd-pipeline.png)

1. **Pull request:** tests on SQLite and MySQL, Semgrep, Trivy, Checkov, TruffleHog, actionlint, and a Terraform plan for dev and prod. One failure blocks the merge.
2. **Merge:** the five images are built once, scanned, pushed to ECR and signed, each with a list of its contents (SBOM).
3. **Dev:** signatures are verified, Terraform deploys the images, and a live test buys a product and checks that private pages are closed.
4. **Prod:** accepts only images that passed in dev, and waits for approval. New store versions go to 10% of visitors first, and an alarm rolls them back.

![A successful deployment to dev](docs/images/dev-run.jpg)

A canary release in prod, with 10% of visitors on the new store version:

![Load balancer sending 90% of visitors to the old version and 10% to the new one](docs/images/canary.jpg)

I also tested the rollback by setting off the error alarm by hand during the 10% stage. ECS started going back 11 seconds later, and all 3,790 test requests sent during that release got a normal answer.

![Three successful store releases and one that was rolled back](docs/images/releases.jpg)

## Moving to a second region

A standby copy of the shop can run in `us-west-2`. Its database follows the main one, and its services stay at zero until they are needed. One workflow stops the main region, promotes the database copy, starts the services and sends visitors over.

I tested it on AWS with a healthy main region. The shop was back in about 7 and a half minutes, and a test purchase passed. The database copy was 0 seconds behind before the switch.

![All five services running in Oregon after the failover](docs/images/second-region.jpg)

## Security

- Staff sign in through Amazon Cognito with an authenticator app. Four roles decide what each person can see and do.
- Dashboards open only from allowed addresses, and each service has its own database login.
- Passwords and keys are kept in AWS Secrets Manager, never in the code.
- Containers run on a read-only file system, and `pip` is removed from the final images.
- The database console is switched off on AWS, both at the load balancer and in the app.

## Problems I solved

**The store restarted every few minutes on AWS.** It ran fine, but its health check kept failing. ECS Service Connect marks traffic as plain `http`, so the store answered the check with a redirect to HTTPS. CloudFront already enforces HTTPS, so I removed the redirect and added a test that sends the same kind of traffic. ([#6](https://github.com/umarfarouk16/acheter/pull/6))

**Order emails could be lost in a crash.** The store saves each email in the same database transaction as the order, then passes it to SQS. If the queue is down, the email waits and is sent later. Notify remembers what it has sent, so a repeated message does not normally send a second email.

![Notifications dashboard with sent and failed emails](docs/images/notifications.jpg)

*The queue in prod: Amazon SES refused order #7 three times, because the address was not verified yet. I verified it, and the next automatic try went through.*

**The deploy role was too strict to create firewall rules.** It could only touch resources tagged as part of this project, and a new rule has no tags yet. I allowed new rules, but only inside this project's own security groups. ([#4](https://github.com/umarfarouk16/acheter/pull/4))

**A public repository can leak account details.** Workflow logs and image signatures are readable by anyone, and both could show the AWS account number. The logs now hide it, and it is removed from each image's contents list before signing. ([#2](https://github.com/umarfarouk16/acheter/pull/2), [#3](https://github.com/umarfarouk16/acheter/pull/3))

**The nightly clean-up left things behind.** Its first real run failed on the last two items, which would have kept costing money. The role was missing one permission, and AWS still showed an IP address as in use just after its gateway was removed. I added the permission and a second try, and the next real run needed that second try and finished by itself. ([#10](https://github.com/umarfarouk16/acheter/pull/10))

## The shop and its admin

| Shop | Store admin |
|---|---|
| ![Product list](docs/images/products.jpg) | ![Store admin dashboard](docs/images/admin.jpg) |

## Run it on your computer

You need Docker.

```bash
git clone https://github.com/umarfarouk16/acheter.git
cd acheter
docker compose up --build
```

| Page | Address |
|---|---|
| Shop | http://localhost:5111/store |
| Store admin | http://localhost:5111 |
| Notifications, warehouse, orders, payments | http://localhost:5001 to http://localhost:5004 |

The local login is `admin` / `changeme`. To buy something, use the test card `4242 4242 4242 4242`, any future date and any 3-digit code. Emails are written to the log, not sent.

To deploy it to your own AWS account, follow [docs/deploy.md](docs/deploy.md).

## Built with

| Area | Tools |
|---|---|
| **App** | Python 3.14, Flask, Gunicorn, MySQL, Redis |
| **AWS** | ECS Fargate, RDS, ElastiCache, SQS, SES, Cognito, CloudFront, WAF, Route 53, S3, ECR, Secrets Manager, CloudWatch |
| **Infrastructure and delivery** | Terraform, Docker, GitHub Actions with OIDC |
| **Security** | Checkov, Trivy, Semgrep, TruffleHog, actionlint, signed images, Dependabot |

## Project status

| Part | Status |
|---|---|
| Dev and prod on AWS | Deployed, and both passed the live test |
| Canary releases | Used in prod |
| Automatic rollback | Tested in prod with an alarm set off by hand, not yet with a broken version |
| Second region for disaster recovery | Failover tested on AWS. Sending visitors back to the main region is not tested yet |
| Payments | Simulated. No real money moves |
