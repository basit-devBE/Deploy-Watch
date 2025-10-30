#!/usr/bin/env python3
"""
Nginx Log Watcher - Monitors Blue/Green deployment for failovers and errors
Sends alerts to Slack when issues are detected
"""

import os
import sys
import json
import time
import requests
from collections import deque
from datetime import datetime, timedelta

# Configuration from environment variables
SLACK_WEBHOOK_URL = os.getenv('SLACK_WEBHOOK_URL', '')
ERROR_RATE_THRESHOLD = float(os.getenv('ERROR_RATE_THRESHOLD', '2.0'))
WINDOW_SIZE = int(os.getenv('WINDOW_SIZE', '200'))
ALERT_COOLDOWN_SEC = int(os.getenv('ALERT_COOLDOWN_SEC', '300'))
MAINTENANCE_MODE = os.getenv('MAINTENANCE_MODE', 'false').lower() == 'true'
LOG_FILE = '/var/log/nginx/access.log'

# State tracking
last_seen_pool = None
request_window = deque(maxlen=WINDOW_SIZE)
last_alert_times = {
    'failover': None,
    'error_rate': None
}

def log(message, level='INFO'):
    """Print timestamped log message"""
    timestamp = datetime.now().strftime('%Y-%m-%d %H:%M:%S')
    print(f"[{timestamp}] [{level}] {message}", flush=True)

def send_slack_alert(alert_type, message, details=None):
    """Send alert to Slack webhook"""
    if not SLACK_WEBHOOK_URL:
        log("No Slack webhook configured, skipping alert", "WARN")
        return False
    
    if MAINTENANCE_MODE:
        log("Maintenance mode enabled, suppressing alert", "INFO")
        return False
    
    # Check cooldown
    if last_alert_times[alert_type]:
        elapsed = (datetime.now() - last_alert_times[alert_type]).total_seconds()
        if elapsed < ALERT_COOLDOWN_SEC:
            log(f"Alert cooldown active for {alert_type} ({int(ALERT_COOLDOWN_SEC - elapsed)}s remaining)", "INFO")
            return False
    
    # Build Slack message
    color = "#ff0000" if alert_type == "error_rate" else "#ffa500"
    emoji = "🚨" if alert_type == "error_rate" else "🔄"
    
    payload = {
        "attachments": [{
            "color": color,
            "title": f"{emoji} {alert_type.replace('_', ' ').title()} Alert",
            "text": message,
            "fields": [
                {
                    "title": "Timestamp",
                    "value": datetime.now().strftime('%Y-%m-%d %H:%M:%S UTC'),
                    "short": True
                },
                {
                    "title": "Alert Type",
                    "value": alert_type.upper(),
                    "short": True
                }
            ],
            "footer": "Blue/Green Deployment Monitor",
            "ts": int(time.time())
        }]
    }
    
    # Add details if provided
    if details:
        for key, value in details.items():
            payload["attachments"][0]["fields"].append({
                "title": key,
                "value": str(value),
                "short": True
            })
    
    try:
        response = requests.post(
            SLACK_WEBHOOK_URL,
            json=payload,
            headers={'Content-Type': 'application/json'},
            timeout=10
        )
        
        if response.status_code == 200:
            log(f"Slack alert sent successfully: {alert_type}", "SUCCESS")
            last_alert_times[alert_type] = datetime.now()
            return True
        else:
            log(f"Slack alert failed: {response.status_code} - {response.text}", "ERROR")
            return False
            
    except Exception as e:
        log(f"Error sending Slack alert: {str(e)}", "ERROR")
        return False

def parse_log_line(line):
    """Parse JSON log line from Nginx"""
    try:
        return json.loads(line.strip())
    except json.JSONDecodeError:
        return None

def check_failover(log_entry):
    """Detect failover events (pool changes)"""
    global last_seen_pool
    
    current_pool = log_entry.get('pool', '').strip()
    
    if not current_pool:
        return
    
    # First request, just record the pool
    if last_seen_pool is None:
        last_seen_pool = current_pool
        log(f"Initial pool detected: {current_pool}")
        return
    
    # Pool changed - failover detected!
    if current_pool != last_seen_pool:
        log(f"FAILOVER DETECTED: {last_seen_pool} → {current_pool}", "ALERT")
        
        message = f"Failover detected: Traffic switched from *{last_seen_pool}* to *{current_pool}*"
        details = {
            "Previous Pool": last_seen_pool,
            "Current Pool": current_pool,
            "Upstream Address": log_entry.get('upstream_addr', 'unknown'),
            "Release ID": log_entry.get('release', 'unknown')
        }
        
        send_slack_alert('failover', message, details)
        last_seen_pool = current_pool

def check_error_rate():
    """Calculate error rate over sliding window"""
    if len(request_window) < WINDOW_SIZE:
        return  # Not enough data yet
    
    error_count = sum(1 for req in request_window if req.get('is_error', False))
    error_rate = (error_count / len(request_window)) * 100
    
    if error_rate > ERROR_RATE_THRESHOLD:
        log(f"🚨 HIGH ERROR RATE: {error_rate:.2f}% (threshold: {ERROR_RATE_THRESHOLD}%)", "ALERT")
        
        message = f"High error rate detected: *{error_rate:.2f}%* over last {WINDOW_SIZE} requests (threshold: {ERROR_RATE_THRESHOLD}%)"
        details = {
            "Error Rate": f"{error_rate:.2f}%",
            "Threshold": f"{ERROR_RATE_THRESHOLD}%",
            "Window Size": WINDOW_SIZE,
            "Errors": error_count,
            "Current Pool": last_seen_pool or "unknown"
        }
        
        send_slack_alert('error_rate', message, details)

def process_log_entry(log_entry):
    """Process a single log entry"""
    # Extract relevant fields
    status = log_entry.get('status', 0)
    upstream_status = log_entry.get('upstream_status', '')
    pool = log_entry.get('pool', '')
    
    # Track errors (5xx status codes)
    is_error = (status >= 500 and status < 600)
    
    # Add to sliding window
    request_window.append({
        'timestamp': time.time(),
        'status': status,
        'upstream_status': upstream_status,
        'pool': pool,
        'is_error': is_error
    })
    
    # Check for failover
    check_failover(log_entry)
    
    # Check error rate
    check_error_rate()

def tail_log_file():
    """Tail nginx log file and process entries in real-time"""
    log("Starting log watcher...")
    log(f"Configuration:")
    log(f"  - Slack Webhook: {'Configured' if SLACK_WEBHOOK_URL else 'NOT CONFIGURED'}")
    log(f"  - Error Rate Threshold: {ERROR_RATE_THRESHOLD}%")
    log(f"  - Window Size: {WINDOW_SIZE} requests")
    log(f"  - Alert Cooldown: {ALERT_COOLDOWN_SEC}s")
    log(f"  - Maintenance Mode: {MAINTENANCE_MODE}")
    log(f"  - Log File: {LOG_FILE}")
    log("")
    
    # Wait for log file to exist
    while not os.path.exists(LOG_FILE):
        log(f"Waiting for log file: {LOG_FILE}")
        time.sleep(2)
    
    log(f"Log file found, starting monitoring...")
    
    # Read existing lines first to get to end of file
    try:
        with open(LOG_FILE, 'r') as f:
            # Read all existing lines to skip to end
            for _ in f:
                pass
    except Exception as e:
        log(f"Note: Could not read existing log entries: {e}", "WARN")
    
    # Now tail the file for new entries
    line_count = 0
    with open(LOG_FILE, 'r') as f:
        # Position at end by reading all current content
        f.read()
        log("Watching for new log entries...")
        
        while True:
            where = f.tell()
            line = f.readline()
            
            if line:
                line_count += 1
                if line_count % 50 == 0:
                    log(f"Processed {line_count} log entries")
                
                log_entry = parse_log_line(line)
                if log_entry:
                    process_log_entry(log_entry)
                else:
                    log(f"Failed to parse log line: {line[:100]}", "WARN")
            else:
                # No new lines, wait a bit and try again
                time.sleep(0.5)
                f.seek(where)

def main():
    """Main entry point"""
    log("=" * 60)
    log("Blue/Green Deployment Log Watcher")
    log("=" * 60)
    
    if not SLACK_WEBHOOK_URL:
        log("WARNING: SLACK_WEBHOOK_URL not set - alerts will not be sent!", "WARN")
        log("Set SLACK_WEBHOOK_URL environment variable to enable Slack alerts", "WARN")
    
    try:
        tail_log_file()
    except KeyboardInterrupt:
        log("Shutting down log watcher...", "INFO")
        sys.exit(0)
    except Exception as e:
        log(f"Fatal error: {str(e)}", "ERROR")
        sys.exit(1)

if __name__ == '__main__':
    main()