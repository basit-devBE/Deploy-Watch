#!/bin/sh
set -e

echo " Starting Nginx with Blue/Green configuration (Stage 3)..."
echo "   Active Pool: ${ACTIVE_POOL}"
echo "   Port: ${PORT}"

# Determine primary and backup based on ACTIVE_POOL
if [ "$ACTIVE_POOL" = "green" ]; then
    PRIMARY="app_green"
    BACKUP="app_blue"
    echo "   Primary: GREEN, Backup: BLUE"
else
    PRIMARY="app_blue"
    BACKUP="app_green"
    echo "   Primary: BLUE, Backup: GREEN"
fi

# Generate nginx configuration with custom log format
cat > /etc/nginx/conf.d/default.conf <<EOF
# Custom log format capturing pool, release, upstream status, and latency
log_format detailed_json escape=json '{'
    '"time_local":"\$time_local",'
    '"remote_addr":"\$remote_addr",'
    '"request":"\$request",'
    '"status":\$status,'
    '"body_bytes_sent":\$body_bytes_sent,'
    '"request_time":\$request_time,'
    '"upstream_addr":"\$upstream_addr",'
    '"upstream_status":"\$upstream_status",'
    '"upstream_response_time":"\$upstream_response_time",'
    '"pool":"\$upstream_http_x_app_pool",'
    '"release":"\$upstream_http_x_release_id"'
'}';

# Blue/Green Upstream with Auto-Failover
upstream backend {
    # Primary server - receives all traffic when healthy
    server ${PRIMARY}:${PORT} max_fails=1 fail_timeout=10s;
    
    # Backup server - only receives traffic when primary fails
    server ${BACKUP}:${PORT} backup max_fails=1 fail_timeout=10s;
    
    # Keep connections alive for better performance
    keepalive 32;
}

# Main server block
server {
    listen 80;
    server_name _;
    
    # Use custom log format
    access_log /var/log/nginx/access.log detailed_json;
    error_log /var/log/nginx/error.log warn;

    # Main application routes
    location / {
        # Pass to upstream
        proxy_pass http://backend;
        
        # Critical: Retry logic for automatic failover
        proxy_next_upstream error timeout http_500 http_502 http_503 http_504;
        proxy_next_upstream_tries 2;
        proxy_next_upstream_timeout 9s;
        
        # Tight timeouts for fast failure detection
        proxy_connect_timeout 2s;
        proxy_send_timeout 3s;
        proxy_read_timeout 3s;
        
        # Preserve client information
        proxy_set_header Host \$host;
        proxy_set_header X-Real-IP \$remote_addr;
        proxy_set_header X-Forwarded-For \$proxy_add_x_forwarded_for;
        proxy_set_header X-Forwarded-Proto \$scheme;
        proxy_set_header Connection "";
        
        # Important: Pass all headers from upstream to client
        proxy_pass_request_headers on;
        
        # Disable buffering for faster failover
        proxy_buffering off;
        proxy_http_version 1.1;
    }
    
    # Health check endpoint for nginx itself
    location /nginx-health {
        access_log off;
        return 200 "nginx healthy\n";
        add_header Content-Type text/plain;
    }
}
EOF

echo "Nginx configuration generated successfully"
echo ""
cat /etc/nginx/conf.d/default.conf
echo ""

# Remove default symlinks and create real log files
echo "Setting up log files..."
rm -f /var/log/nginx/access.log /var/log/nginx/error.log
touch /var/log/nginx/access.log /var/log/nginx/error.log
chmod 644 /var/log/nginx/access.log /var/log/nginx/error.log
echo "Log files created"

echo "Starting Nginx..."

# Start nginx in foreground
exec nginx -g 'daemon off;'