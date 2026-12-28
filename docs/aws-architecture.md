# Acheter on AWS: architecture plan (Free plan edition)

Written 2026-12-24. The Terraform and the pipeline were written on 2026-12-25, and dev and prod were deployed and tested on AWS on 2026-12-27. A canary release and a rollback were tested in prod the same day. A failover to the standby region was tested on 2026-12-28: the shop was back in about 7 and a half minutes. Setup steps: [deploy.md](deploy.md).

**In short:** CloudFront with a WAF firewall and a load balancer in front, five ECS Fargate services in private subnets, then MySQL and Redis behind them, across two availability zones with a standby in a second region. GitHub Actions scans, builds and deploys it all, signing in to AWS through OIDC.

**The main constraint:** this is designed for an AWS account on the **Free plan**, which has a small, fixed amount of credit. When the credit runs out, AWS closes the account. This design costs about $0.50 an hour, so it cannot stay on. It is built for a session, shown, then destroyed the same day.

## 1. Budget

| Environment | What runs | Per hour | $20 lasts |
|---|---|---|---|
| **dev** | One copy of everything, one zone for data. For building and testing | about $0.27 | about 74 hours |
| **prod** | Two copies of everything, two zones. For the demo | about $0.50 | about 40 hours |
| **prod + recovery** | Adds the standby region with its services running | about $0.75 | about 26 hours |

A workable split, leaving some spare:

| Use | Hours | Cost |
|---|---|---|
| Build and test in dev | 20 | $5.40 |
| High availability and scaling tests in prod | 8 | $4.00 |
| Recovery drill, prod + recovery | 4 | $3.00 |
| Final demo, prod + recovery | 4 | $3.00 |
| **Total** | **36** | **$15.40** |

**Rules that protect the credit:**

1. A nightly GitHub job destroys dev and prod, in case someone forgets. Avoid running both at once, because together they cost about $0.77 an hour.
2. AWS Budgets sends email alerts at $5, $10 and $15 of new spending. Alerts can arrive hours late, so they are a backup to rule 1.
3. Most development happens in Docker Compose on your computer, which is free.
4. Before a session, check the account for servers left running from other work. Even a small one uses credit every day.

<details>
<summary>How the prod price adds up</summary>

| Item | Per hour |
|---|---|
| Fargate, 10 tasks at 0.5 vCPU and 1 GB | $0.247 |
| NAT gateways, 2 | $0.090 |
| RDS MySQL `db.t4g.micro` Multi-AZ, 20 GB | $0.038 |
| Load balancer | $0.031 |
| Redis-compatible cache, 2 × `cache.t4g.micro` | $0.026 |
| Public IPv4 addresses, 4 | $0.020 |
| WAF, 3 rules | $0.011 |
| CloudFront (always-free allowance: 1 TB and 10 million requests a month) | $0.000 |
| Secrets, logs, alarms (rough) | $0.020 |
| **Total** | **$0.483** |

From AWS public list prices for `us-east-1`, December 2026. Tax and heavy traffic are not included.
</details>

## 2. Architecture

![Architecture diagram](aws-architecture.png)

The same design in short form:

```mermaid
flowchart TB
  user([Customer or staff]) --> dns[Route 53<br/>cyberfk.live] --> cf

  subgraph web["Tier 1: web"]
    cf["CloudFront + WAF"] --> alb["Application Load Balancer<br/>public subnets, 2 zones"]
  end

  subgraph app["Tier 2: app. ECS Fargate, private subnets, namespace acheter-prod"]
    store["acheter-store :5111"]
    payments["acheter-payments :5004"]
    orders["acheter-orders :5003"]
    warehouse["acheter-warehouse :5002"]
    notify["acheter-notify :5001"]
    store --> payments
    store --> orders
    store <--> warehouse
  end

  subgraph data["Tier 3: data. Isolated subnets, no internet route"]
    rds[("RDS MySQL Multi-AZ<br/>one database per service")]
    redis[("Redis (ElastiCache Valkey)<br/>rate limits, product cache")]
  end

  alb --> store
  alb -. "staff dashboards, allowed IPs only" .-> warehouse
  app --> rds
  store --> redis
  store --> s3[("S3 uploads")]
  cf -- "product images" --> s3
  store -- "order emails" --> sqs[Amazon SQS] --> notify
  notify -- "SMTP 587, TLS" --> ses[Amazon SES]
  sm[Secrets Manager] -. "injected at task start" .-> app
  rds == "cross-region replica" ==> dr[("us-west-2 standby")]
```

Flask produces the storefront's HTML, so there is no separate front-end server. The web tier is CloudFront, WAF and the load balancer.

## 3. Main decisions

| Area | Choice | Why |
|---|---|---|
| Containers | ECS Fargate, one service per microservice | No servers to patch, and each service scales alone |
| Service-to-service calls | ECS Service Connect, with one namespace per environment: `acheter-dev` and `acheter-prod` | Names stay the same as in Docker Compose (`http://acheter-payments:5004`) |
| Database | RDS MySQL `db.t4g.micro` | One of the two sizes AWS allows on the Free plan |
| Data ownership | One RDS instance, with a separate database and login per service | Services cannot read each other's data, without paying for five instances. They do share one failure point |
| Redis | ElastiCache running Valkey | Works with the normal Redis client, and costs 20% less than the Redis engine |
| Order emails | Amazon SQS queue between store and notify | Checkout does not wait for email, and failed emails are retried |
| Email sending | Amazon SES over SMTP | The existing `acheter-ses` module covers most of it |
| Secrets | Secrets Manager, injected by ECS | The app keeps reading normal environment variables |
| Web address | `cyberfk.live` | Your new domain. The shop uses the main address, and staff dashboards use subdomains. |
| Environments | `dev` and `prod`, with no staging | dev is the cheap place to test, and prod is the full design. A third environment would use credit without proving anything new |
| Web edge | CloudFront with AWS WAF attached | Attacks are blocked before they reach the load balancer, and images and CSS load faster. Uses pay-as-you-go pricing, which stays in the free allowance |

### dev and prod

| | dev | prod |
|---|---|---|
| Purpose | Prove a version works | Show the full design |
| Copies of each service | 1 | 2 or more, with auto scaling |
| Database and Redis | One copy each | A second copy in another zone |
| Releases | Rolling update | Canary for the store |
| Recovery region | No | Optional |
| Approval | No, starting it is the decision | Yes |
| Address | `dev.cyberfk.live`, open only to your IP address | `cyberfk.live` |
| Dashboards | `warehouse-dev.cyberfk.live` | `warehouse.cyberfk.live` |

- **An image must pass its test purchase in dev before prod accepts it.** Prod gets that same image, not a rebuild.
- Both use the same Terraform modules with different settings. Each has its own network, database, secrets and state file.
- The dashboard names use `warehouse-dev`, not `warehouse.dev`, so that the existing certificate covers them.
- **The trade-off of having no staging:** failover, scaling and canary releases are first tried in prod. That is fine here, because prod has no real customers and is rebuilt each session.

## 4. App changes needed first

Found by reading the current code. All of this is free to do and test locally. The first five block a reliable launch.

**Status, 2026-12-27:** 1, 3, 4, 5, 7, 8, 9, 11 and 14 are done. 2 is done for the store. The other four services create their own tables as they start, which was tested with two copies starting together. 10 is done for MySQL but not for SMTP, and 6 is enforced at the load balancer. Still open: 12 and 13.

| # | Problem today | On ECS this means | Fix |
|---|---|---|---|
| 1 | Payments, orders, warehouse and notify store data in SQLite under `/data` | Data is lost on every deploy, and two copies of a service disagree | Move all four to MySQL. The store's own MySQL mode also needs testing |
| 2 | The store creates tables and seed data as it starts | Several tasks starting together can collide and crash | Run migrations as a one-off ECS task before each deploy |
| 3 | Rate limits are kept in memory and use the connecting IP address | All shoppers look like one visitor, so the whole shop shares 30 orders an hour | Trust exactly two proxies (CloudFront and the load balancer) with `ProxyFix`, and keep limits in Redis |
| 4 | `/health` on the store queries the database | A short database failover makes ECS replace every store task | Keep `/health` to "is the process alive" and add `/ready` for monitoring |
| 5 | Uploads use a `public-read` ACL | Uploads fail on a private bucket | Keep the bucket private and serve images through CloudFront |
| 6 | `/internal/*` on the store is protected only by a key | Internal endpoints are exposed to the internet | Return 404 for `/internal/*` at the load balancer |
| 7 | `/sql` lets a logged-in admin read any table | One stolen password exposes all customer data | Turn it off on AWS |
| 8 | `ALWAYS_CC_EMAIL` is read under the wrong name | Copy emails never send | One-line fix in `acheter-notify/app.py` |
| 9 | If loading secrets fails, the store uses the default `SECRET_KEY` | Admin sessions could be forged | Refuse to start in production with default values |
| 10 | SMTP does not check the server's certificate, and MySQL connects without TLS | Traffic could be intercepted | Verify certificates on both |
| 11 | Checkout calls notify directly and nothing retries a failed email | A short email fault loses the message | Send through SQS ([section 8](#email-queue)) |
| 12 | All dashboards share one admin password, and changes are not recorded | Nobody can tell who changed what | Staff logins and an audit trail ([section 16](#16-running-it-like-a-real-business)) |
| 13 | Logs are plain text with no request ID | An order cannot be followed across services | JSON logs with a shared request ID |
| 14 | Package versions are open-ended (`flask>=3.0`) | Two builds of the same commit can differ | Pin them in lock files |

The backend checks are in `tests/`, and the pipeline runs them on every pull request.

## 5. Redis

| Use | How | If Redis is down |
|---|---|---|
| Rate limits | All store tasks share one count per visitor. Setting: `RATELIMIT_STORAGE_URL` | Each task falls back to its own in-memory count |
| Product cache (planned, not built) | Product lists kept for 60 seconds, and cleared when an admin edits a product | The store reads from MySQL |

- Checkout always reads stock and prices from MySQL, never from the cache, so it cannot sell from an out-of-date count.
- Prod runs a primary and a replica in different zones, with automatic failover. Encryption and a password are on.
- Redis holds nothing that must survive, so it is not copied to the standby region.
- The store needs the `redis` Python package. Docker Compose gets a Valkey container, so local and AWS behave the same.

## 6. Network

VPC `10.20.0.0/16` across two availability zones:

| Subnets | Contains | Internet access |
|---|---|---|
| Public, 2 × /24 | Load balancer, NAT gateways | In and out |
| Private app, 2 × /20 | Fargate tasks | Out only, through NAT |
| Isolated data, 2 × /24 | RDS, Redis | None |

Security groups allow only these paths:

| From | To | Port |
|---|---|---|
| CloudFront (AWS managed address list) | Load balancer | 443 |
| Load balancer | Each service | That service's own port |
| Store | Payments, orders, warehouse | 5004, 5003, 5002 |
| Store and notify | SQS, through NAT | 443 |
| Warehouse | Store | 5111 |
| All services | RDS | 3306 |
| Store | Redis | 6379 |

- Each staff dashboard gets its own hostname, such as `warehouse.cyberfk.live`, because every service serves its dashboard at `/`.
- A free S3 gateway endpoint keeps S3 and image-layer traffic off the NAT gateways.
- Traffic between containers stays inside the VPC but is not encrypted. Service Connect can add TLS, but that needs a paid private certificate authority.

### CloudFront and WAF

| Path | CloudFront does |
|---|---|
| `/static/*` and product images | Serves both from S3 and caches them |
| Everything else, including cart, checkout and admin | Never caches, and passes the request straight through. Caching these could show one customer's page to another |

WAF is attached to CloudFront and has three rules:

1. AWS's common rule set, which blocks typical web attacks. It starts in count-only mode, so we can check that it does not block real checkouts or image uploads.
2. A limit on requests from one address, to slow down floods and password guessing.
3. Staff dashboards and the store's admin pages open only from your IP address.

- **Nobody can go around the firewall.** The load balancer accepts traffic only from CloudFront's addresses, and only with a secret header that CloudFront adds. The header is needed because other AWS customers use the same CloudFront addresses.
- CloudFront's WAF and certificate must be created in `us-east-1`. The load balancer needs its own certificate in each region.
- Both are created and destroyed with each session. WAF costs about $8 a month if left on. CloudFront is slow to create and remove, so allow for that before a demo.

### Domain setup

Done on 2026-12-24, outside Terraform:

- A Route 53 zone for `cyberfk.live`, which costs $0.50 a month. Namecheap points to its nameservers, and the domain resolves.
- A free ACM certificate in `us-east-1` for `cyberfk.live` and `*.cyberfk.live`. AWS has issued it.

Both get imported into `envs/shared` and protected from deletion. A new zone would get different nameservers and break the domain. Still to do: a certificate in `us-west-2`, and verifying the domain for email.

## 7. Services and auto scaling

Every task gets 0.5 vCPU and 1 GB. AWS recommends reserving 0.25 vCPU of that for the Service Connect proxy.

| Service | dev | prod (min to max) | Scales on |
|---|---|---|---|
| store | 1 | 2 to 4 | CPU at 60% |
| payments | 1 | 2 to 3 | CPU at 60% |
| orders | 1 | 2 to 3 | CPU at 60% |
| warehouse | 1 | 2 to 3 | CPU at 60% |
| notify | 1 | 2 to 3 | Number of emails waiting in the queue |

- The low maximums protect both the credit and the small database, which accepts a limited number of connections.
- The maximum of 16 tasks needs 8 vCPUs. The account's Fargate limit in `us-east-1` is 30.
- A short load test makes the store scale from 2 to 4 during the demo.
- The store is released with a [canary deployment](#canary-releases). The other four use rolling updates, and the ECS circuit breaker rolls them back if new tasks fail to start.
- The store scales on CPU rather than request count, because canary releases switch between two target groups and a request count follows only one of them.
- **First launch only:** tasks see only the names that existed when they were deployed. The store and warehouse call each other, so deploy warehouse, then store, then redeploy warehouse.

## 8. Secrets and email

Plain settings go in the task definition. Secrets go in Secrets Manager, and each service can read only its own. `<env>` is `dev` or `prod`, and the two never share values:

| Secret | Read by |
|---|---|
| `acheter/<env>/store` (session key) | store |
| `acheter/<env>/staff-login` (Cognito app secret) | all five |
| `acheter/<env>/service-key` | store, orders, warehouse, notify |
| `acheter/<env>/payments-key` | store, payments |
| `acheter/<env>/redis` | store |
| `acheter/<env>/db/<service>` | that service only |
| `acheter/<env>/smtp` | notify |
| `acheter/<env>/admin-login` (shared admin password) | all five in the standby region, which has no Cognito |
| `acheter/<env>/db/admin` | the release task only |
| `acheter/<env>/edge` (CloudFront and test tokens) | release tests |

- Terraform creates the values with ephemeral resources and write-only arguments, so they stay out of its state file. The exceptions are the SMTP key, the Cognito app secret and the two CloudFront tokens, because AWS needs or returns them in plain form. Access to the state bucket must be restricted.
- ECS reads secrets only when a task starts. After changing one, redeploy the services that use it.
- **Email works in SES test mode.** The account can send up to 200 emails a day, only to addresses you have verified. That is enough for a demo: verify your own address and order with it.

### Email queue

1. The store saves the order, puts a message on the `acheter-<env>-emails` queue, and finishes checkout.
2. A small worker in notify reads the message and sends the email through SES.
3. The worker deletes the message only after the email is sent. If sending fails, SQS makes the message available again.
4. After five failed tries, the message moves to a dead-letter queue and an alarm emails you. It can be sent again after the fault is fixed.

- **No duplicate emails.** SQS can deliver a message twice, so each one carries an ID. Notify records the ID in MySQL and skips messages it has already sent.
- **If the queue cannot be reached,** the order still succeeds. The store marks its email as unsent and tries again later.
- **Access** uses the ECS task roles, so there is no extra password. The store can only send, and notify can only read and delete. The queue is encrypted.
- **On your computer,** the store keeps calling notify directly when no queue address is set, so Docker Compose needs nothing new. Automated tests cover the queue worker.
- **Only email uses a queue.** Payments must answer during checkout. Orders and warehouse already catch up at the next sync.
- Notify stays in the namespace, but on AWS no other service calls it directly.
- **Cost:** none expected, because demo use stays well inside the free monthly allowance.

## 9. GitHub Actions

![CI/CD pipeline](cicd-pipeline.png)

1. **Check:** every pull request runs the tests, scanners and a Terraform plan at the same time. One failure blocks the merge.
2. **Build:** merging builds each image once, then scans, pushes and signs it. Nothing running on AWS changes.
3. **Test in dev:** you pick a version. Terraform builds dev if it is not running, the database is migrated, the services start, and a test purchase runs. A pass marks that image as ready for prod.
4. **Release to prod:** you read the plan and approve. The first run of a session builds prod. Later releases send the store out as a canary.
5. **Look after it:** nightly destroy, image rescans and package updates run on a schedule.

Terraform's state lock lets only one job change an environment at a time, so the nightly destroy waits if a release is running.

| Workflow | Runs on | Does |
|---|---|---|
| `checks.yml` | Every pull request | Tests, scanners and `terraform plan` for dev and prod; required before merging |
| `images.yml` | Merge to main | Builds, scans, pushes and signs images, tagged by commit SHA |
| `nightly-scan.yml` | Every night | Rescans the current images and opens an issue for new problems |
| `dev.yml` | By hand | Builds dev if needed, deploys the version you pick, and runs a test purchase |
| `prod-up.yml` | By hand, with your approval | Shows the plan, builds prod, migrates, deploys and tests. You choose whether to include the recovery region |
| `release.yml` | By hand, with your approval | Releases a new version while prod is running. The store goes out as a canary |
| `destroy.yml` | By hand and every night | Destroys dev, prod or both |
| `failover.yml` | By hand, with your approval | Runs the recovery steps |

**Scanners.** One tool per risk:

| Risk | Tool |
|---|---|
| Terraform mistakes | Checkov |
| Insecure app code | Semgrep |
| Vulnerable Docker images | `trivy image`, before the push |
| Vulnerable Python packages | `trivy fs` on the lock files |
| Leaked passwords and keys | TruffleHog |

- **Checkov** blocks the merge on any failed check, because it needs a paid Prisma Cloud key to filter by severity. Where the demo breaks a rule on purpose, such as no deletion protection, the check is skipped in the code with a written reason.
- **Trivy** and **Semgrep** block on their high and critical findings. **TruffleHog** blocks on any live secret.
- Checkov is pinned. The current release is 3.4.17.

Each scanner must be seen to fail on a deliberately bad sample before we rely on it.

### Canary releases

This is a blue/green deployment with a canary step. **Blue** is the current store version and **green** is the new one, and both run side by side during a release. Outside a release there is only one.

A new store version first gets 10% of visitors. Everyone else stays on the current version until it proves itself. ECS does this itself, with its `CANARY` deployment strategy.

```mermaid
flowchart LR
  new["Start new version<br/>beside the old one"] --> test["Smoke test it<br/>no customers yet"]
  test --> ten["10% of traffic<br/>5 minutes"]
  ten --> all["100% of traffic<br/>watch 5 minutes"]
  all --> done["Remove old version"]
  test -- "fails" --> back["Back to old version"]
  ten -- "alarm" --> back
  all -- "alarm" --> back
```

**Automatic rollback** happens when a CloudWatch alarm sees server errors, slow responses or unhealthy tasks in the new version. The old version keeps running until the end, so going back does not need a new deployment.

**Which services:** the store only. It gets the public traffic that makes a 10% sample useful. Service Connect also supports canary for the other four, so payments could be added later.

**What it needs:**

- Two target groups and a test route on the load balancer, plus a role that lets ECS move traffic between them. Terraform ignores the traffic split, because ECS controls it.
- **Database changes that work with both versions.** Both run at once, so a release may add a column but not rename or remove one. Removal waits for a later release.
- **Static files in S3, in a folder per version.** Otherwise a page from the new version could load CSS from the old one, and CloudFront would cache the mismatch.
- **Traffic during the demo.** With no visitors, 10% of nothing proves nothing, so a small load test runs during each release.

**Cost:** the store runs twice as many tasks during a release, about $0.05 an hour extra.

**To demonstrate it:** release a visible change and watch it reach 10%, then 100%. Then release a test version that returns errors, and watch it roll back by itself.

**Signing in with OIDC.** GitHub gets a short-lived AWS session, so there are no AWS keys to leak. Each role trusts only this repository and one specific context:

| Role | Trusted context | Can do |
|---|---|---|
| `gha-plan` | Pull requests and the `main` branch | Read infrastructure and state, but not secret values |
| `gha-images` | `main` branch | Push images |
| `gha-dev` | `dev` environment, `main` branch only | Create dev and deploy to it |
| `gha-prod` | `prod` environment, needs approval | Create prod, release to it, and fail over |
| `gha-destroy` | `destroy` environment, no approval | Delete dev and prod resources only |

- Use a **public** repository. Approval gates are free there, while GitHub lists them as an Enterprise feature for private ones.
- Repositories created after July 15, 2026 send an identity that includes numeric IDs. The trust rule must match it exactly.
- Pull requests from other people's forks get the tests and scanners, but no AWS access.
- Actions are pinned to full commit SHAs.

## 10. High availability

This describes prod. Dev has one copy of everything and no failover.

| If this fails | What happens |
|---|---|
| One container | ECS replaces it while the other keeps serving |
| One availability zone | The load balancer uses the other zone, and ECS starts replacements there |
| Primary database | RDS switches to its standby, typically in one to two minutes. Checkout returns errors until then |
| Redis primary | The replica takes over. The shop keeps working |
| Payments service | Checkout stops safely and the customer is not charged. Browsing still works |
| Warehouse or orders service | Orders continue. The next sync brings the service up to date |
| Notify or the email server | Orders continue. Emails wait in the queue and are sent when it recovers |
| Bad store release | The canary rolls back after reaching about 10% of visitors |

## 11. Disaster recovery

**Targets:** back online within 60 minutes (RTO), losing no more than 5 minutes of data (RPO). These are goals until a drill proves them.

The standby in `us-west-2` exists only when prod runs with **recovery** turned on. It has its own network, load balancer, MySQL read replica, secrets and image copies, with ECS services at zero until needed.

**Failover,** started by a person so that two databases never accept orders at once:

1. Confirm the main region is down, and stop its services if they can still be reached.
2. Promote the replica in `us-west-2` to a full database.
3. Scale ECS up and run the smoke test.
4. Switch traffic. CloudFront finds the load balancer through a Route 53 failover record, which follows a health check tied to an alarm in `us-west-2`. Customers keep using `cyberfk.live`.

- CloudFront's own origin failover is not enough, because it does not retry checkouts (POST requests).
- The steps are also kept as a script you can run yourself, in case GitHub is down. They do not use Terraform.
- Replication copies mistakes too. RDS automatic backups cover deleted or corrupted data, and we test one restore.
- The standby has its own empty email queue. Emails still waiting in the main region are sent only when that region returns.
- **Between sessions there is nothing to recover.** Code and infrastructure are in Git, and demo data is created fresh each time.

## 12. Check these on day one

AWS's documentation did not settle whether the Free plan allows these. Each is a quick test in the first dev session, before anything depends on it:

| Feature | If it is blocked |
|---|---|
| RDS Multi-AZ | Show failover for ECS and Redis, and restore the database from backup |
| RDS replica in another region | Copy a snapshot to `us-west-2` instead. More data could be lost, up to the last snapshot |
| RDS backups kept longer than one day | Keep one day |

The alternative is upgrading to a Paid plan. That lifts the limits, keeps the remaining credit, and stops the account closing at zero. After the credit is gone, **your card is charged**, and you cannot switch back. I would stay on the Free plan unless a blocked feature really matters to the demo.

## 13. Terraform layout

This extends the existing `modules/` and `envs/` folders:

```text
terraform/
  bootstrap/        state bucket, OIDC provider, GitHub roles, budget (run once by hand)
  modules/
    network/        VPC, subnets, NAT, endpoints
    platform/       joins the modules below into one copy of the shop (used by dev, prod and prod-dr)
    edge/           CloudFront, WAF, DNS records
    load-balancer/  load balancer, routing rules, canary rollback alarms
    ecs-cluster/    cluster and Service Connect namespace
    ecs-service/    one microservice: task, roles, scaling, alarms (used 5 times)
    database/       RDS, backups, replica
    cache/          Redis (Valkey)
    storage/        S3 uploads
    queue/          email queue and dead-letter queue
    secrets/        Secrets Manager
    smtp-login/     SMTP login and settings for one environment
    staff-login/    Cognito accounts, roles and MFA
    staff-login-client/  one environment's connection to those accounts
    release-test/   checks a new store version before customers see it
    failover-switch/ alarm and health check that move customers to us-west-2
    monitoring/     dashboard, alarms, log retention
    acheter-ses/    verifies the email domain
  envs/
    shared/         stays on, costs cents: DNS zone, image registry, certificates, SES, staff accounts
    dev/            one copy of everything
    prod/           the full design
    prod-dr/        us-west-2, with its own state file
```

- State lives in S3 with native locking (`use_lockfile`), replacing the DynamoDB lock table in the current `backend.tf` files.
- `dev` and `prod` must destroy cleanly: no deletion protection, no final database snapshot, and secrets deleted without a waiting period. A permanent shop needs the opposite settings.
- Upgrade the AWS provider from 5.x to 6.x while nothing is deployed. The current releases are provider 6.75 and Terraform 1.17; 1.14.3 is installed.
- The existing `dev` and `prod` folders are reused. The email domain is verified in `envs/shared`, because both environments send from the same domain. Each environment creates its own SMTP login.

## 14. Build order

| Phase | Work | AWS cost | Finished when |
|---|---|---|---|
| 0. Repository | Own public Git repository, tests, README, Dependabot, versions pinned | None | Tests pass in GitHub Actions |
| 1. App | Section 4 changes, plus Redis, the email queue, staff roles, audit trail, JSON logs and customer data rules | None | All checks pass locally on MySQL and Redis, with two copies of every service |
| 2. Foundation | Bootstrap, OIDC, scanners, image signing, Cognito, budget alerts, import of the domain and certificate | About $0.50 a month | A pull request shows a plan, and each scanner blocks a bad sample |
| 3. dev | Everything in one copy, monitoring, runbooks, plus the section 12 checks | About $5 | A purchase works, its email arrives, and destroy leaves nothing behind |
| 4. prod | Two zones, scaling, canary releases, drills 1 to 9 | About $4 | The shop survives a stopped task and a database failover, scales in a load test, rolls back a bad canary by itself, and still sends an email for an order placed while notify was stopped |
| 5. Recovery | Standby region, drill 10 | About $3 | A drill meets the 60-minute and 5-minute targets |
| 6. Evidence | Decision records and drill results written up ([section 15](#15-failure-drills-and-evidence)) | None beyond phases 4 and 5 | All ten drills have a saved result, including any that failed |

**Before phase 2:** create an administrator user with MFA and use it for the AWS CLI. Do not use the account's root user, and delete any root access keys.

## 15. Failure drills and evidence

The drills break things on purpose and record what happens. They prove that the design works, and turn the recovery targets into measured results.

| # | Drill | Where | Passes when |
|---|---|---|---|
| 1 | Stop one store task | prod | The shop keeps serving, and ECS replaces the task |
| 2 | Stop every task in one zone | prod | The other zone keeps serving while ECS starts replacements |
| 3 | Force a database failover | prod | Checkout recovers by itself, and no paid order is lost |
| 4 | Fail over Redis | prod | Browsing and checkout keep working |
| 5 | Stop notify, then place an order | prod | The email arrives after notify restarts, and only once |
| 6 | Stop payments, then try to check out | prod | Checkout fails with a clear message, and no order is marked paid |
| 7 | Release a broken store version | prod | The canary rolls back by itself |
| 8 | Run a load test | prod | The store scales from 2 to 4 tasks, then back down |
| 9 | Restore the database from a backup | prod | The restored data matches a known order |
| 10 | Fail over to `us-west-2` | prod + recovery | A purchase works within 60 minutes, with at most 5 minutes of data lost |

Drill 2 imitates a zone failure for the containers only. It does not cut the zone's network. Drill 3 needs RDS Multi-AZ, which [section 12](#12-check-these-on-day-one) checks first.

**For every drill:**

1. Write down the expected result first.
2. Keep a small, steady stream of test orders running, so that any errors show up.
3. Record the time of the failure, the first alarm, and full recovery.
4. Compare the result with the target. If it fails, fix the cause and repeat the drill.

**What to save,** in `docs/drills/`:

- One page per drill: expected result, timeline, actual result and what changed afterwards
- Screenshots of the dashboard, alarms, ECS events and the canary rollback
- A results table with the target and the measured time side by side
- One short incident report, written for the drill that taught the most

Save everything **before destroying prod**, because its logs and dashboards go with it. The repository is public, so use made-up customers, and hide account IDs, IP addresses and email addresses in screenshots.

**Cost:** the drills use the 8 prod hours and 4 recovery hours already in the [budget](#1-budget). Rehearse drills 1, 5 and 6 in Docker Compose first, where they are free. For drill 5 locally, the automated queue test stands in for SQS.

## 16. Running it like a real business

These ten items cover who has access, how problems are noticed, and how the project stays healthy. This is the plan, and not all of it is built: the audit trail, JSON logs with request IDs, tracing, runbooks, customer data rules, decision records and API reference are still to do.

### 1. Tests

| Kind | Covers | Runs |
|---|---|---|
| Unit | Prices, stock, totals and card checks | Every pull request |
| Service | Each service against real MySQL and Redis containers | Every pull request |
| Contract | The store and the services it calls agree on fields and errors | Every pull request |
| Purchase | A full order in Docker Compose, both approved and declined | Every pull request |
| Smoke | One purchase on AWS | Every deployment |

The checks in `tests/` are the starting point. They must all pass before merging.

### 2. Staff logins

On AWS, staff sign in through Amazon Cognito, with one account per person and an authenticator app for MFA. It replaces one admin password shared by all five dashboards. **Built on 2026-12-27** and used on AWS the same day.

| Role | Can do |
|---|---|
| Admin | Everything, including products and staff access |
| Warehouse | Change stock and shipping status. Sees customer details on orders, to ship them. Cannot cancel, refund or deliver |
| Support | View orders, customers and emails |
| Viewer | View dashboards, without customer details |

- Each service checks the role on the server for every action. Hiding a button is not enough.
- The login happens inside the apps, not at the load balancer, because canary releases need ECS to control the store's routing rule.
- The IP address limit in WAF stays as a second layer.
- Accounts live in `envs/shared`, so they survive between sessions. Docker Compose keeps the simple password login.
- Cognito works in one region. The standby uses the shared admin password instead. Customers are not affected, because they do not log in.

### 3. Audit trail

- Every change to a price, product, stock level, order status or customer records who did it, when, and the old and new values. It is saved in the same database transaction as the change.
- The app's database login can add audit records, but not edit or delete them.
- CloudTrail already keeps 90 days of AWS management activity at no charge. A permanent shop would also store it in a locked S3 bucket.

### 4. Monitoring

- **Logs:** JSON, with the service, version, request ID and result. The request ID follows an order through every service, including the email queue.
- **Traces:** OpenTelemetry sends checkout timings to AWS X-Ray, showing which service was slow. Every request is traced during drills, and a sample otherwise.
- **One dashboard:** orders per minute, checkout success, response time, errors by service, tasks, database, Redis, and emails waiting.
- **Alarms by email:** the targets below, failed payments, fewer than two healthy tasks, database storage and connections, replica lag, and messages in the dead-letter queue.

### 5. Reliability targets

| Target | Goal |
|---|---|
| Checkouts that finish without a system error | 99.9% |
| Shop pages that load within 500 ms | 95% |
| Order emails sent within 2 minutes | 99% |
| Orders charged twice | None |

A declined card is not a system error. In a short demo a single failure can miss 99.9%, so report the counts beside the percentage. If a target is missed, reliability work comes before new features.

### 6. Runbooks

Short guides in `docs/runbooks/`, each with what the alarm means, what to check, the safest fix and how to confirm it worked. Every alarm links to its runbook:

- Failed or rolled-back release
- Database slow, full or failed over
- Checkout or payment errors
- Emails stuck in the queue
- Leaked key or password
- Region failover and return

### 7. Trusted images

1. The pipeline builds and scans the image, then records its exact digest.
2. It signs a statement of which commit and workflow built it, using GitHub attestations. These are free for public repositories.
3. It saves a list of everything inside the image (SBOM).
4. The deployment checks the signature first, and deploys that digest. Unsigned images are refused.

ECR tags cannot be overwritten.

### 8. Ongoing updates

- Dependabot opens weekly pull requests for Python packages, base images, GitHub Actions and Terraform providers. A person approves them, and all checks must pass.
- A nightly job rescans the current images and opens an issue when it finds a new high or critical problem.
- A cleanup rule removes untagged images after 14 days, but never one that is deployed.

### 9. Customer data

| Data | Kept for |
|---|---|
| Name, email, phone and address | 90 days after the last order, then anonymised |
| Orders and payments, without personal details | As long as the shop runs |
| Sent email text | 30 days |
| Logs | 14 days |

- An admin can anonymise a customer on request. This also reaches the copies in orders, warehouse, payments and notify.
- Logs never contain names, emails, addresses or card details.
- These periods are starting points for a demo. A real shop needs legal advice on them.

### 10. Documentation

- **README:** what the project is, the diagram, how to run it, and the drill results
- **Decision records** in `docs/decisions/`: one page each for ECS, MySQL, Service Connect, SQS, canary releases and the recovery design, including what was rejected
- **API reference:** an OpenAPI file per service, checked by the contract tests
- **Production gaps:** the list in section 17, stated openly

**Cost:** these should add only cents per session, mainly for logs, alarms and traces. Check the real figure after the first dev session.

## 17. If the shop becomes permanent

The same design would cost about $350 a month for prod alone, without the standby region. Before leaving it on: move to a Paid plan, use a larger database with longer backups, turn on deletion protection, and request SES production access.

A real company would also add these. They are left out here because of cost, or because they add little to a short demo:

| Left out | Why |
|---|---|
| Separate AWS accounts for dev and prod | Joining AWS Organizations would move the account off the Free plan |
| GuardDuty and Security Hub | They detect threats over time, and the demo runs for hours |
| Encryption between containers | Needs a paid private certificate authority |
| A real payment provider, such as Stripe | Payments are simulated, and the shop should say so |
| An outside penetration test | Paid work, useful only for a live shop |

## Sources

- [Free plan rules and account closure](https://docs.aws.amazon.com/awsaccountbilling/latest/aboutv2/free-tier-plans.html), [Free Tier FAQs](https://aws.amazon.com/free/free-tier-faqs/), [RDS on the Free plan](https://aws.amazon.com/rds/free/), [ElastiCache pricing](https://aws.amazon.com/elasticache/pricing/)
- [Service Connect components and proxy sizing](https://docs.aws.amazon.com/AmazonECS/latest/developerguide/service-connect-concepts-deploy.html), [Service Connect TLS](https://docs.aws.amazon.com/AmazonECS/latest/developerguide/service-connect-tls.html)
- [ECS canary deployments](https://docs.aws.amazon.com/AmazonECS/latest/developerguide/canary-deployment.html), [required resources](https://docs.aws.amazon.com/AmazonECS/latest/developerguide/canary-deployment-implementation.html)
- [CloudFront pay-as-you-go pricing and free allowance](https://aws.amazon.com/cloudfront/pricing/pay-as-you-go/)
- [Disaster recovery with Route 53](https://aws.amazon.com/blogs/networking-and-content-delivery/creating-disaster-recovery-mechanisms-using-amazon-route-53/)
- [GitHub environments and approval rules](https://docs.github.com/en/actions/reference/workflows-and-actions/deployments-and-environments)
- Prices: AWS public price list files for ECS, RDS, VPC, load balancing, ElastiCache, WAF and Secrets Manager
