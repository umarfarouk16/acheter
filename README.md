# Acheter

Acheter is a demo electronics shop, built to show how a small company could run an online store on AWS. Customers browse, pay and get an email. Staff manage stock, orders and payments. Behind it are five Python microservices, two AWS regions, and a pipeline that tests, signs and releases every change.

![The Acheter shop running on AWS](docs/images/shop.jpg)

[![Checks](https://github.com/umarfarouk16/acheter/actions/workflows/checks.yml/badge.svg)](https://github.com/umarfarouk16/acheter/actions/workflows/checks.yml)
[![Images](https://github.com/umarfarouk16/acheter/actions/workflows/images.yml/badge.svg)](https://github.com/umarfarouk16/acheter/actions/workflows/images.yml)
[![Dev](https://github.com/umarfarouk16/acheter/actions/workflows/dev.yml/badge.svg)](https://github.com/umarfarouk16/acheter/actions/workflows/dev.yml)

**At a glance**

- **Five services** on ECS Fargate, each with its own database, talking over a private network
- **230 AWS resources** in production and 165 in the standby region, all created by Terraform
- **No stored AWS keys:** GitHub signs in with OIDC and uses a separate, limited role for each job
- **More than 500 automated checks** on every pull request, plus four security scanners
- **Tested on AWS:** a canary release, an automatic rollback and a move to a second region

> The live site is not always on. To keep costs low, I start it for demos and remove it afterwards. You can [run the whole shop on your computer](#run-it-on-your-computer) with one command.

**Contents:** [Architecture](#architecture) · [What happens when a customer buys](#what-happens-when-a-customer-buys) · [Design decisions](#design-decisions) · [Network and security](#network-and-security) · [Pipeline](#pipeline) · [When something fails](#when-something-fails) · [Second region](#moving-to-a-second-region) · [Cost](#cost) · [Problems I solved](#problems-i-solved) · [Run it](#run-it-on-your-computer) · [Status](#project-status)

## Architecture

![AWS architecture](docs/aws-architecture.png)

The shop has three tiers. Each one can be reached only from the tier in front of it.

| Tier | What runs there | Its job |
|---|---|---|
| **Web** | Route 53, CloudFront, a WAF firewall and an Application Load Balancer | Takes requests from the internet, filters them and sends them to the right service |
| **App** | Five ECS Fargate services in private subnets | Runs the shop. The services find each other by name through ECS Service Connect |
| **Data** | RDS MySQL and a Redis-compatible cache, in subnets with no internet route | Stores orders, stock and payments, and counts requests for rate limits |

Product images and CSS are served from S3 through CloudFront, so they do not load the services.

### The five services

| Service | Job | Production copies |
|---|---|---|
| **store** | Shop, checkout and admin pages. Holds the master record of orders and stock | 2 to 4 |
| **payments** | Approves, declines and refunds payments (simulated, with test cards) | 2 to 3 |
| **orders** | Order history and tracking | 2 to 3 |
| **warehouse** | Stock and shipping | 2 to 3 |
| **notify** | Sends order emails | 2 to 3 |

Notify adds copies when emails pile up in the queue. The others add copies when their CPU passes 60%.

The production cluster, with two copies of each service in separate zones:

![Prod ECS cluster with five active services and ten running tasks](docs/images/ecs-cluster.jpg)

## What happens when a customer buys

```mermaid
sequenceDiagram
    actor Customer
    participant Store
    participant Payments
    participant Queue as SQS queue
    participant Notify
    Customer->>Store: Place order
    Store->>Store: Check prices, reserve stock
    Store->>Payments: Charge the card
    Payments-->>Store: Approved
    Store->>Store: Confirm order and note the email, in one transaction
    Store->>Queue: Order email
    Store->>Store: Update warehouse and orders services
    Store-->>Customer: Order confirmed
    Queue->>Notify: Deliver message
    Notify->>Customer: Email through Amazon SES
```

- **Prices come from the database,** never from the browser.
- **Stock is reserved before the card is charged,** so nobody pays for an item that has just sold out. A declined card releases it.
- **An unclear payment is never guessed.** If payments does not answer, the order is put on hold and the customer is asked not to pay again.
- **Email cannot slow down or break checkout,** because it goes through a queue.
- **Warehouse and orders can be down** without stopping a sale. The store sends them the full picture each time, so they catch up on the next update.

## Design decisions

| Choice | Why |
|---|---|
| **ECS Fargate** instead of servers or Kubernetes | There are no servers to patch, and each service scales alone |
| **One MySQL instance, with a separate database and login for each service** | Services cannot read each other's data, without paying for five instances. The cost is one shared point of failure |
| **Service Connect** for calls between services | Names such as `http://acheter-payments:5004` are the same on AWS and in Docker Compose |
| **A queue for email only** | Payments must answer during checkout, but an email can wait and be tried again |
| **Canary releases for the store only** | It gets the public traffic, so a 10% sample tells you something. The other services use rolling updates |
| **Dev and prod, with no staging** | Prod is rebuilt for each session and has no real customers, so a third environment would mostly add cost |

### Dev and prod

Both come from the same Terraform modules, with different settings.

| | Dev | Prod |
|---|---|---|
| **Purpose** | Prove that a version works | Run the full design |
| **Copies of each service** | 1 | 2 or more, in two zones |
| **Database and Redis** | One copy each | A standby copy in another zone |
| **Store releases** | Rolling update | Canary with rollback |
| **Needs approval** | No | Yes |
| **Who can open it** | Allowed addresses only | The shop is public. Dashboards are not |

## Network and security

| Subnets | What is inside | Internet access |
|---|---|---|
| **Public** | Load balancer and NAT gateways | In and out |
| **Private** | The five services | Out only |
| **Isolated** | MySQL and Redis | None |

- **Nobody can go around the firewall.** The load balancer accepts traffic only from CloudFront, and only with a secret header that CloudFront adds.
- **The firewall limits each address** to 1,000 requests in five minutes, and opens the dashboards only to allowed addresses. AWS's common attack rules are on too, but only count matches for now.
- **Staff sign in through Amazon Cognito** with an authenticator app. Each service checks the person's role on the server for every action.
- **Passwords and keys are in AWS Secrets Manager,** and each service can read only the ones it needs.
- **Containers run on a read-only file system,** and `pip` is removed from the final images.
- **The database console is switched off on AWS,** both at the load balancer and in the app.

| Staff role | Can do |
|---|---|
| **Admin** | Everything |
| **Warehouse** | Change stock and shipping status |
| **Support** | View orders, customers and emails |
| **Viewer** | View dashboards, without customer details |

## Pipeline

![CI/CD pipeline](docs/cicd-pipeline.png)

1. **Pull request:** tests on SQLite and MySQL, security scans, and a Terraform plan for dev and prod. One failure blocks the merge.
2. **Merge:** the five images are built once, scanned, pushed to ECR and signed, each with a list of its contents (SBOM).
3. **Dev:** signatures are verified, Terraform deploys the images, and a live test buys a product and checks that private pages are closed.
4. **Prod:** accepts only images that passed in dev, and waits for approval. These are the same images, not a rebuild.

| Risk | Tool that looks for it |
|---|---|
| Mistakes in the Terraform code | Checkov |
| Insecure app code | Semgrep |
| Vulnerable packages and images | Trivy |
| Leaked passwords and keys | TruffleHog |

![A successful deployment to dev](docs/images/dev-run.jpg)

### Canary releases and rollback

A new store version starts next to the old one. A private test opens three of its pages, then it gets **10% of visitors for five minutes**, then everyone. Alarms watch for server errors, slow pages and failed health checks. If one goes off, ECS sends everyone back to the old version, which is still running.

<img src="docs/images/canary.jpg" width="420" alt="Load balancer sending 90% of visitors to the old version and 10% to the new one">

I tested the rollback by setting off the error alarm by hand during the 10% stage. ECS started going back 11 seconds later, and all 3,790 test requests sent during that release got a normal answer.

![Three successful store releases and one that was rolled back](docs/images/releases.jpg)

## When something fails

This is what the design does in production. The last column shows what I have tested on AWS so far.

| If this fails | What happens | Tested on AWS |
|---|---|---|
| A bad store version | The canary goes back to the old version | Yes, with an alarm set off by hand |
| The email service refuses a message | It is tried up to five times, then kept in a failed queue | Yes |
| The whole region | The shop moves to a second region | Yes, with a healthy main region |
| One container | ECS replaces it while the other copy keeps serving | Not yet |
| One zone | The copies in the other zone keep serving | Not yet |
| The main database | RDS switches to its standby copy | Not yet |
| Redis | Its replica takes over. Without Redis, each copy counts requests by itself | Not yet |

## Moving to a second region

A standby copy of the shop can run in `us-west-2`. Its database follows the main one, and its services stay at zero until they are needed. A person starts the move, so that two databases never accept orders at once. One workflow then:

1. Stops the main region
2. Turns the database copy into a full database
3. Starts the services
4. Sends visitors to the new region, at the same web address

| | Target | Measured |
|---|---|---|
| **Time until the shop is back** | 60 minutes | **About 7 and a half minutes** |
| **Data that could be lost** | 5 minutes | The copy was **0 seconds** behind before the switch |

This was a planned test. In a real outage, someone would first have to notice the problem and decide to move.

![All five services running in Oregon after the failover](docs/images/second-region.jpg)

## Cost

| What is running | About |
|---|---|
| Dev | $0.27 an hour |
| Prod | $0.50 an hour |
| Prod with the second region | $0.75 an hour |

Left on all month, prod alone would cost about $350. So environments are built when needed, a nightly job removes them, and budget alerts are a second safety net. Only small shared parts stay, such as the domain, the images and the staff accounts.

## Problems I solved

**The store restarted every few minutes on AWS.** It ran fine, but its health check kept failing. ECS Service Connect marks traffic as plain `http`, so the store answered the check with a redirect to HTTPS. CloudFront already enforces HTTPS, so I removed the redirect and added a test that sends the same kind of traffic. ([#6](https://github.com/umarfarouk16/acheter/pull/6))

**Order emails could be lost in a crash.** The store saves each email in the same database transaction as the order, then passes it to SQS. If the queue is down, the email waits and is sent later. Notify remembers what it has sent, so a repeated message does not normally send a second email.

![Notifications dashboard with sent and failed emails](docs/images/notifications.jpg)

*The queue in prod: Amazon SES refused the email for one order three times, because the address was not verified yet. I verified it, and the next automatic try went through.*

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

## Project layout

```text
acheter-store/  acheter-payments/  acheter-orders/  acheter-warehouse/  acheter-notify/
                      the five services, each with its own Dockerfile
terraform/bootstrap/  state storage and the GitHub roles, set up once
terraform/modules/    18 building blocks: network, database, queue, firewall and more
terraform/envs/       shared, dev, prod and prod-dr (the second region)
.github/workflows/    checks, images, dev, prod, release, failover and destroy
tests/                full purchases, staff roles, the email queue and two copies at once
docs/                 the full architecture plan and the deployment guide
```

## Built with

| Area | Tools |
|---|---|
| **App** | Python 3.14, Flask, Gunicorn, MySQL, Redis |
| **AWS** | ECS Fargate, RDS, ElastiCache, SQS, SES, Cognito, CloudFront, WAF, Route 53, S3, ECR, Secrets Manager, CloudWatch |
| **Infrastructure and delivery** | Terraform, Docker, GitHub Actions with OIDC |
| **Security** | Checkov, Trivy, Semgrep, TruffleHog, signed images, Dependabot |

## Project status

| Part | Status |
|---|---|
| Dev and prod on AWS | Deployed, and both passed the live test |
| Canary releases | Used in prod |
| Automatic rollback | Tested with an alarm set off by hand, not yet with a broken version |
| Second region | Failover tested. Sending visitors back is not tested yet |
| Payments | Simulated. No real money moves |
| Order emails | Amazon SES is in test mode, so emails reach only verified addresses |

**What I would add next:** a record of every staff change, request IDs that follow an order through all the services, and the failure tests marked "Not yet" above. For a real company, I would also put dev and prod in separate AWS accounts and use a real payment provider.

The full plan, with the reasons behind each choice, is in [docs/aws-architecture.md](docs/aws-architecture.md).
