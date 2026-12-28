# Deploying Acheter to AWS

How to set up the pipeline once, and how to run a session. The design and its reasons are in [aws-architecture.md](aws-architecture.md).

## What works today

All five services store their data in MySQL on AWS, each in its own database with its own login. They were tested on a local MySQL with two copies of every service running at once. On your computer they still use SQLite, unless `MYSQL_HOST` is set.

On 2026-12-27 the one-time setup was done: bootstrap, shared and the GitHub settings. Dev has been deployed and passed its live test. So has prod, which accepts only a version that passed in dev.

On AWS, order emails go through SQS, and staff sign in to the store's admin pages and the four dashboards through Cognito. Both work in dev. On your computer nothing changes: the store calls notify directly, and the shared admin login still works.

## Set up once

You need the AWS CLI, Terraform 1.14 or newer, `gh` and `jq`.

1. **Stop using the root user.** Create an administrator with MFA, sign the AWS CLI in as that user, and delete the root access key.

   ```bash
   aws configure set region us-east-1 --profile acheter-admin
   aws login --profile acheter-admin
   eval "$(aws configure export-credentials --profile acheter-admin --format env)"
   ```

   Terraform cannot read an `aws login` session for its state bucket, so the last line hands it the temporary credentials. They last about 15 minutes. Run that line again when Terraform or the AWS CLI says they have expired.
2. **Create the repository.** Make it public, so that approvals are free. Put this folder in its own Git repository and push it.
3. **Bootstrap:** state bucket, GitHub roles and budget.

   ```bash
   cd terraform/bootstrap
   cp terraform.tfvars.example terraform.tfvars   # fill it in
   terraform init && terraform apply
   ```

   Then move its state into the new bucket:

   ```bash
   printf 'terraform {\n  backend "s3" {\n    key = "bootstrap/terraform.tfstate"\n    region = "us-east-1"\n    encrypt = true\n    use_lockfile = true\n  }\n}\n' > backend.tf
   terraform init -migrate-state -backend-config="bucket=$(terraform output -raw state_bucket)"
   ```

   Commit `backend.tf`.
4. **Shared:** adopts the domain and certificate, and creates the image registry, email domain, staff accounts and alerts. The plan must say **2 to import** and **0 to destroy**.

   ```bash
   cd ../envs/shared
   cp terraform.tfvars.example terraform.tfvars   # fill it in
   terraform init -backend-config="bucket=$(terraform -chdir=../../bootstrap output -raw state_bucket)"
   terraform apply
   ```

   AWS then sends two emails, one per region. Click the link in both, or no alarm reaches you.

   Then create your own staff account. Cognito emails you a temporary password, and the first sign-in asks for a new one and an authenticator app:

   ```bash
   POOL=$(terraform output -raw staff_user_pool_id)
   aws cognito-idp admin-create-user --user-pool-id "$POOL" --username YOU@EXAMPLE.COM \
     --user-attributes Name=email,Value=YOU@EXAMPLE.COM Name=email_verified,Value=true
   aws cognito-idp admin-add-user-to-group --user-pool-id "$POOL" --username YOU@EXAMPLE.COM --group-name admin
   ```

   The groups are `admin`, `warehouse`, `support` and `viewer`. An account without a group can sign in but sees nothing.
5. **GitHub settings:** environments, approval, secrets, and the rule that checks must pass. The AWS role and bucket names are saved as secrets, because they contain the account number and the logs are public.

   ```bash
   scripts/github-setup.sh OWNER/REPO
   ```

   If the nightly workflows are paused, turn on the nightly destroy before the first dev run, and the nightly scan once there are images:

   ```bash
   gh workflow enable destroy.yml
   gh workflow enable nightly-scan.yml
   ```

   To get a copy of every order email: `gh secret set ALWAYS_CC_EMAIL`. While SES is in test mode, that address must be verified in SES first.

## Run a session

1. Merge a pull request. **Images** builds, scans, pushes and signs.
2. Run **Dev**. It builds dev, buys something and marks the images as ready.
3. Run **Prod up**, read the plan, approve.
4. Run **Release** to send out a newer version as a canary.
5. Run **Destroy** when you finish. It also runs every night at 05:17 UTC.

Staff accounts are shared by dev and prod, and survive **Destroy**. A changed role or a disabled account takes effect within an hour, when the session ends. Signing out of one dashboard does not close the others.

The standby region has no Cognito. After a failover, use the shared admin login:

```bash
aws secretsmanager get-secret-value --secret-id acheter/prod/admin-login --region us-west-2 --query SecretString --output text
```

If your home IP address changes, update it with `gh secret set STAFF_CIDRS --body '["YOUR_IP/32"]'` and deploy again.

## If something goes wrong

| Problem | What to do |
|---|---|
| Dev or prod fails with `AccessDenied` | The roles are narrow. All of them have been used on AWS, but not yet for a canary release or the standby region. Add the named action in `terraform/bootstrap/github_roles.tf` and apply bootstrap |
| The release task failed | Its log is printed in the workflow. The old version keeps running |
| A store release rolled back | Look at the `acheter-prod-store-*` alarms and the log group `/aws/lambda/acheter-prod-release-test` |
| `Saved plan is stale` | Something changed after the plan was made. Run the workflow again |
| Destroy failed | GitHub opens an issue. Run it again, because leftovers use credit |
| Customers get no emails, or the failed-queue alarm fires | Look for errors in notify's log. After fixing the cause, open the `-emails-failed` queue in the SQS console and choose **Start DLQ redrive** |
| Sign-in shows `redirect_mismatch` | The address is not on the Cognito app's list. It comes from `hostnames` in the environment's `main.tf` |
| us-east-1 is down | Run **Failover**, or `scripts/failover.sh start` from your computer |

After a failover, do not run Terraform on `prod-dr` except to destroy it. Rebuild both regions before the next session.

GitHub turns off scheduled workflows after 60 days without activity in the repository. If that happens, the nightly destroy stops too.

## Run the checks on your computer

```bash
python tests/e2e.py                                        # five services, 124 checks
docker compose -f tests/compose.mysql.yml up -d --wait     # MySQL and Redis
TEST_MYSQL=1 python tests/e2e.py                           # the same checks on MySQL
python tests/staff_login.py                                # Cognito sign-in and roles, with a stand-in
python tests/email_queue.py                                # email queue, with a stand-in. Also takes TEST_MYSQL=1
python tests/store_mysql.py                                # two copies of every service
docker compose -f tests/compose.mysql.yml down -v
```

Payments, orders, warehouse and notify each hold a copy of the same `db.py`, and all five services hold the same `staff.py`. If you change one, copy it to the others.

To change a Python package, edit the service's `requirements.in` and rebuild its lock file with the command at the top of `requirements.txt`.
