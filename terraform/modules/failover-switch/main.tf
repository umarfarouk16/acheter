# The switch that sends customers to the standby region. It lives in the standby
# region, so it still works when the main region is down.
#
# scripts/failover.sh sends the value 1. The alarm goes off, Route 53 treats the
# main region as unhealthy, and CloudFront starts using the standby. Sending 0
# switches back. Nothing flips it automatically, so two databases can never
# accept orders at once.
data "aws_region" "standby" {}

resource "aws_cloudwatch_metric_alarm" "switch" {
  #checkov:skip=CKV_AWS_319:Route 53 watches this alarm, so it needs no actions of its own
  alarm_name          = "${var.name}-failover-switch"
  alarm_description   = "In alarm: customers use the standby region"
  namespace           = "Acheter/Failover"
  metric_name         = "UseStandby"
  dimensions          = { Environment = var.name }
  statistic           = "Maximum"
  period              = 60
  evaluation_periods  = 1
  threshold           = 1
  comparison_operator = "GreaterThanOrEqualToThreshold"
  treat_missing_data  = "ignore" # stay where it is until the next value
}

resource "aws_route53_health_check" "switch" {
  type                            = "CLOUDWATCH_METRIC"
  cloudwatch_alarm_name           = aws_cloudwatch_metric_alarm.switch.alarm_name
  cloudwatch_alarm_region         = data.aws_region.standby.region
  insufficient_data_health_status = "LastKnownStatus"

  tags = { Name = "${var.name}-main-region" }
}
