# Blue/Green Deployment Runbook

## Overview

This runbook provides operational guidance for the Blue/Green deployment system with automated monitoring and alerting via Slack. The system monitors nginx logs for error rates and failover events, sending real-time alerts to operators.

---

## Table of Contents

1. [Alert Types](#alert-types)
2. [Operational Procedures](#operational-procedures)
3. [Troubleshooting Guide](#troubleshooting-guide)
4. [Deployment Procedures](#deployment-procedures)
5. [System Health Checks](#system-health-checks)
6. [Emergency Procedures](#emergency-procedures)

---

## Alert Types

### 1.  High Error Rate Alert

**Alert Message:**
```
 Error Rate Alert

High error rate detected: X.XX% over last 200 requests (threshold: 2.0%)

• Error Rate: X.XX%
• Threshold: 2.0%
• Window Size: 200
• Errors: XX
• Current Pool: blue/green
• Timestamp: YYYY-MM-DD HH:MM:SS UTC
```

**What It Means:**
- The system has detected more than 2% of requests returning 5xx errors (500-599 status codes) in the last 200 requests
- This indicates potential application issues, resource exhaustion, or infrastructure problems
- The alert includes the current active pool to help identify which deployment is problematic

**Severity:** **HIGH** 

**Immediate Actions:**

1. **Check Application Logs**
   ```bash
   # Check logs for the active pool
   docker compose logs app_blue --tail=100
   docker compose logs app_green --tail=100
   ```

2. **Verify Service Health**
   ```bash
   # Check if services are healthy
   docker compose ps
   
   # Test health endpoints
   curl http://localhost:8080/healthz
   ```

3. **Review Error Patterns**
   ```bash
   # Check nginx logs for specific errors
   docker compose exec nginx grep '"status":5' /var/log/nginx/access.log | tail -20 | jq .
   ```

4. **Check System Resources**
   ```bash
   # Check container resources
   docker stats --no-stream
   ```

**Response Actions:**

- **If error rate < 10%:** Monitor closely, investigate root cause
- **If error rate 10-25%:** Consider switching to backup pool
- **If error rate > 25%:** Immediately switch to backup pool and investigate

**Switch to Backup Pool:**
```bash
# If blue is failing, switch to green
sed -i 's/ACTIVE_POOL=blue/ACTIVE_POOL=green/' .env
docker compose up -d nginx

# Or vice versa
sed -i 's/ACTIVE_POOL=green/ACTIVE_POOL=blue/' .env
docker compose up -d nginx
```

**Follow-up:**
- Investigate root cause in logs
- Fix the issue in the failing pool
- Verify fix before switching back

---

### 2.  Failover Alert

**Alert Message:**
```
 Failover Alert

Failover detected: Traffic switched from blue to green

• Previous Pool: blue
• Current Pool: green
• Upstream Address: 172.20.0.X:3000
• Release ID: vX.X.X-green-XXXX
• Timestamp: YYYY-MM-DD HH:MM:SS UTC
```

**What It Means:**
- Nginx has automatically failed over from the primary pool to the backup pool
- This typically happens when the primary pool fails health checks
- Traffic is now being served by the backup pool

**Severity:** **MEDIUM** 

**Immediate Actions:**

1. **Verify Failover Was Successful**
   ```bash
   # Check which pool is now active
   curl -I http://localhost:8080 | grep -i x-app-pool
   
   # Verify app is responding
   curl http://localhost:8080
   ```

2. **Check Why Primary Failed**
   ```bash
   # Check the failed pool's health
   docker compose ps app_blue  # or app_green
   
   # Check logs for errors
   docker compose logs app_blue --tail=100
   ```

3. **Review Health Check Failures**
   ```bash
   # Check nginx error logs
   docker compose exec nginx cat /var/log/nginx/error.log | tail -50
   ```

**Response Actions:**

- **Automatic Failover:** Normal behavior when primary is unhealthy
- **Investigate Failed Pool:** Determine root cause of failure
- **Restore Primary:** Fix and restore the failed pool when ready

**Restore Failed Pool:**
```bash
# Restart the failed container
docker compose restart app_blue  # or app_green

# Wait for health check
sleep 15

# Verify it's healthy
docker compose ps app_blue
```

**When to Escalate:**
- Repeated failovers (more than 3 in 1 hour)
- Both pools are failing
- Unable to restore the failed pool

---

## Operational Procedures

### Checking Current Active Pool

```bash
# Method 1: Via HTTP headers
curl -I http://localhost:8080 | grep -i x-app-pool

# Method 2: Check .env file
grep ACTIVE_POOL .env

# Method 3: Check nginx config
docker compose exec nginx cat /etc/nginx/conf.d/default.conf | grep -A 2 "upstream backend"
```

### Switching Active Pool (Manual)

```bash
# Current pool
CURRENT=$(grep ACTIVE_POOL .env | cut -d'=' -f2)
echo "Current pool: $CURRENT"

# Switch pool
if [ "$CURRENT" = "blue" ]; then
    NEW_POOL="green"
else
    NEW_POOL="blue"
fi

echo "Switching to: $NEW_POOL"

# Update and apply
sed -i "s/ACTIVE_POOL=.*/ACTIVE_POOL=$NEW_POOL/" .env
docker compose up -d nginx

# Verify
curl -I http://localhost:8080 | grep -i x-app-pool
```

### Viewing Logs

```bash
# All containers
docker compose logs -f

# Specific service
docker compose logs -f nginx
docker compose logs -f app_blue
docker compose logs -f app_green
docker compose logs -f alert_watcher

# Nginx access logs (structured JSON)
docker compose exec nginx tail -f /var/log/nginx/access.log | jq .

# Filter for errors only
docker compose exec nginx tail -f /var/log/nginx/access.log | jq 'select(.status >= 500)'

# Alert watcher activity
docker compose logs alert_watcher | grep -E "ALERT|SUCCESS"
```

### Monitoring Real-Time Traffic

```bash
# Watch active pool
watch -n 1 'curl -sI http://localhost:8080 | grep -E "X-App-Pool|X-Release-Id"'

# Monitor error rate
watch -n 5 'docker compose logs alert_watcher | grep "ERROR RATE" | tail -5'

# Watch service status
watch -n 2 'docker compose ps'
```

---

## Troubleshooting Guide

### Issue: Not Receiving Slack Alerts

**Symptoms:**
- Errors/failovers happening but no Slack notifications
- Watcher logs show "Slack alert failed"

**Diagnosis:**
```bash
# Check webhook URL is configured
docker compose exec alert_watcher env | grep SLACK_WEBHOOK_URL

# Check watcher is running
docker compose ps alert_watcher

# Check for alert cooldown
docker compose logs alert_watcher | grep -i cooldown
```

**Resolution:**
```bash
# Test webhook manually
curl -X POST -H 'Content-type: application/json' \
  --data '{"text":"Test alert"}' \
  "$SLACK_WEBHOOK_URL"

# If webhook failed, regenerate in Slack and update .env
nano .env  # Update SLACK_WEBHOOK_URL

# Restart watcher
docker compose restart alert_watcher
```

---

### Issue: Watcher Not Detecting Errors

**Symptoms:**
- Errors visible in nginx logs but no alerts
- Watcher shows "Processed X log entries" but no alerts

**Diagnosis:**
```bash
# Check if watcher can read logs
docker compose exec alert_watcher cat /var/log/nginx/access.log | wc -l

# Check error threshold
docker compose exec alert_watcher env | grep ERROR_RATE_THRESHOLD

# Check window size
docker compose exec alert_watcher env | grep WINDOW_SIZE
```

**Resolution:**
```bash
# Verify log file is being written
docker compose exec nginx tail -5 /var/log/nginx/access.log

# Check for 5xx errors (only these trigger alerts)
docker compose exec nginx grep '"status":5' /var/log/nginx/access.log | tail -10

# Restart watcher to reset state
docker compose restart alert_watcher
```

---

### Issue: Both Pools Unhealthy

**Symptoms:**
- Both containers showing unhealthy status
- 502 Bad Gateway errors
- Nginx cannot reach any upstream

**Diagnosis:**
```bash
# Check both containers
docker compose ps app_blue app_green

# Check network connectivity
docker compose exec nginx ping app_blue -c 3
docker compose exec nginx ping app_green -c 3

# Check application logs
docker compose logs app_blue app_green --tail=50
```

**Resolution:**
```bash
# Restart both applications
docker compose restart app_blue app_green

# Wait for health checks
sleep 15

# Verify health
docker compose ps

# If still failing, check for resource issues
docker stats --no-stream

# Full restart if needed
docker compose down
docker compose up -d
```

---

### Issue: High Latency

**Symptoms:**
- Slow response times
- High `request_time` in nginx logs

**Diagnosis:**
```bash
# Check request times in logs
docker compose exec nginx tail -100 /var/log/nginx/access.log | \
  jq -r '.request_time' | \
  awk '{sum+=$1; count++} END {print "Avg:", sum/count, "s"}'

# Check upstream response times
docker compose exec nginx grep '"request_time"' /var/log/nginx/access.log | \
  tail -20 | jq '.upstream_response_time'

# Check container resources
docker stats --no-stream
```

**Resolution:**
- Scale if resource constrained
- Investigate application performance
- Check database/external service latency

---

## Deployment Procedures

### Zero-Downtime Deployment

```bash
#!/bin/bash
# deploy.sh - Zero-downtime deployment script

set -e

echo " Starting Blue-Green Deployment"

# 1. Determine current active pool
CURRENT_POOL=$(grep ACTIVE_POOL .env | cut -d'=' -f2)
echo "Current active pool: $CURRENT_POOL"

# 2. Determine target pool (opposite of current)
if [ "$CURRENT_POOL" = "blue" ]; then
    TARGET_POOL="green"
    TARGET_IMAGE_VAR="GREEN_IMAGE"
else
    TARGET_POOL="blue"
    TARGET_IMAGE_VAR="BLUE_IMAGE"
fi

echo "Target pool: $TARGET_POOL"

# 3. Pull new image
NEW_IMAGE="${1:-yimikaade/wonderful:latest}"
echo "Pulling image: $NEW_IMAGE"
docker pull "$NEW_IMAGE"

# 4. Update target pool
echo "Updating $TARGET_POOL pool..."
sed -i "s|$TARGET_IMAGE_VAR=.*|$TARGET_IMAGE_VAR=$NEW_IMAGE|" .env
docker compose up -d "app_$TARGET_POOL"

# 5. Wait for health check
echo "Waiting for health check..."
sleep 15

# 6. Verify health
if docker compose ps "app_$TARGET_POOL" | grep -q "healthy"; then
    echo " $TARGET_POOL pool is healthy"
else
    echo " $TARGET_POOL pool failed health check"
    echo "Rolling back..."
    docker compose stop "app_$TARGET_POOL"
    exit 1
fi

# 7. Switch traffic
echo "Switching traffic to $TARGET_POOL..."
sed -i "s/ACTIVE_POOL=.*/ACTIVE_POOL=$TARGET_POOL/" .env
docker compose up -d nginx

# 8. Verify switch
sleep 3
ACTIVE=$(curl -sI http://localhost:8080 | grep -i x-app-pool | cut -d' ' -f2 | tr -d '\r')
echo "Active pool is now: $ACTIVE"

# 9. Success
echo " Deployment complete!"
echo " Monitor Slack for alerts"
echo " Check logs: docker compose logs -f alert_watcher"
```

**Usage:**
```bash
chmod +x deploy.sh
./deploy.sh yimikaade/wonderful:v2.0.0
```

---

### Rollback Procedure

If a deployment goes wrong:

```bash
# Quick rollback: switch back to previous pool
sed -i 's/ACTIVE_POOL=green/ACTIVE_POOL=blue/' .env  # or vice versa
docker compose up -d nginx

# Verify rollback
curl -I http://localhost:8080 | grep -i x-app-pool

# Check application is working
curl http://localhost:8080
```

---

## System Health Checks

### Daily Health Check

```bash
#!/bin/bash
# daily-health-check.sh

echo "=== Blue/Green Deployment Health Check ==="
echo "Date: $(date)"
echo ""

# 1. Container Status
echo "1. Container Status:"
docker compose ps
echo ""

# 2. Active Pool
echo "2. Active Pool:"
curl -sI http://localhost:8080 | grep -i x-app-pool
echo ""

# 3. Recent Errors
echo "3. Recent Errors (last hour):"
ERROR_COUNT=$(docker compose exec nginx grep '"status":5' /var/log/nginx/access.log | \
  grep "$(date -u '+%d/%b/%Y:%H')" | wc -l)
echo "Error count: $ERROR_COUNT"
echo ""

# 4. Alert History
echo "4. Recent Alerts:"
docker compose logs alert_watcher | grep "SUCCESS" | tail -5
echo ""

# 5. Resource Usage
echo "5. Resource Usage:"
docker stats --no-stream
echo ""

echo "=== Health Check Complete ==="
```

---

## Emergency Procedures

### Complete System Failure

If the entire system is down:

```bash
# 1. Check all services
docker compose ps

# 2. Restart everything
docker compose down
docker compose up -d

# 3. Monitor startup
docker compose logs -f

# 4. Wait for services to be healthy (30-60 seconds)
sleep 30

# 5. Verify system is operational
curl http://localhost:8080
docker compose ps
```

### Alert Storm (Too Many Alerts)

If receiving too many alerts:

```bash
# Temporarily enable maintenance mode
docker compose exec alert_watcher sh -c 'export MAINTENANCE_MODE=true'

# Or update .env and restart
sed -i 's/MAINTENANCE_MODE=false/MAINTENANCE_MODE=true/' .env
docker compose restart alert_watcher

# Fix the underlying issue

# Re-enable alerts
sed -i 's/MAINTENANCE_MODE=true/MAINTENANCE_MODE=false/' .env
docker compose restart alert_watcher
```

---

## Configuration Reference

### Environment Variables

| Variable | Default | Description |
|----------|---------|-------------|
| `ACTIVE_POOL` | `blue` | Current active pool (blue or green) |
| `BLUE_IMAGE` | - | Docker image for blue pool |
| `GREEN_IMAGE` | - | Docker image for green pool |
| `RELEASE_ID_BLUE` | - | Release identifier for blue pool |
| `RELEASE_ID_GREEN` | - | Release identifier for green pool |
| `SLACK_WEBHOOK_URL` | - | Slack webhook URL for alerts |
| `ERROR_RATE_THRESHOLD` | `2` | Error rate percentage threshold (%) |
| `WINDOW_SIZE` | `200` | Number of requests to analyze |
| `ALERT_COOLDOWN_SEC` | `300` | Seconds between same alert type |
| `MAINTENANCE_MODE` | `false` | Suppress alerts when true |
| `PORT` | `3000` | Application port |

### Nginx Configuration

- **Nginx Port:** 8080
- **Health Check:** `/nginx-health`
- **Log Format:** JSON with structured fields
- **Failover:** Automatic with `backup` directive
- **Timeouts:** 2-3 seconds for fast failover

### Health Check Parameters

- **Interval:** 5 seconds
- **Timeout:** 3 seconds
- **Retries:** 3
- **Start Period:** 10 seconds
- **Endpoint:** `/healthz`

---

## Support Contacts

- **Slack Channel:** Check `SLACK_WEBHOOK_URL` destination
- **On-Call Engineer:** [Your contact info]
- **Escalation:** [Team lead contact]

---

## Useful Commands Quick Reference

```bash
# Check active pool
curl -I http://localhost:8080 | grep -i x-app-pool

# Switch pools
sed -i 's/ACTIVE_POOL=blue/ACTIVE_POOL=green/' .env && docker compose up -d nginx

# View all logs
docker compose logs -f

# View structured nginx logs
docker compose exec nginx tail -f /var/log/nginx/access.log | jq .

# Check for errors
docker compose exec nginx grep '"status":5' /var/log/nginx/access.log | tail -20

# Restart specific service
docker compose restart app_blue

# Check service health
docker compose ps

# Test deployment
./test_deployment.sh

# Deploy new version
./deploy.sh yimikaade/wonderful:v2.0.0
```

---

## Changelog

| Date | Version | Changes |
|------|---------|---------|
| 2025-10-30 | 1.0 | Initial runbook created |

---

*Last Updated: October 30, 2025*
