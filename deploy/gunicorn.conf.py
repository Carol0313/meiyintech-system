"""
Gunicorn 生产环境配置文件
用法: gunicorn magnesium_order_platform.wsgi:application -c deploy/gunicorn.conf.py
"""
import multiprocessing
import os

# 项目目录（与 systemd WorkingDirectory 一致）
PROJECT_DIR = os.environ.get(
    'MAGNESIUM_PROJECT_DIR',
    '/home/magnesium/magnesium_order_platform',
)
LOG_DIR = os.path.join(PROJECT_DIR, 'logs', 'gunicorn')

# 服务器套接字绑定
bind = "127.0.0.1:8000"

# 工作进程数：小内存 ECS 用 2，避免 PDF 处理 OOM 导致 502
workers = int(os.environ.get('GUNICORN_WORKERS', '2'))

# 工作进程类型: sync (适用于CPU密集型/标准Django应用)
worker_class = "sync"

# 每个工作进程处理的最大请求数，超过后自动重启（防内存泄漏）
max_requests = 1000
max_requests_jitter = 100

# 超时时间（秒）— 大 PDF 上传需更长
timeout = int(os.environ.get('GUNICORN_TIMEOUT', '300'))
keepalive = 5

# 连接积压
backlog = 2048

# 进程名称
proc_name = "magnesium"

# 守护进程模式（由systemd管理时设为False）
daemon = False

# PID文件
pidfile = "/tmp/magnesium.pid"

# 日志配置（写入项目目录，避免非 root 用户无法写 /var/log/gunicorn）
accesslog = os.path.join(LOG_DIR, "magnesium_access.log")
errorlog = os.path.join(LOG_DIR, "magnesium_error.log")
loglevel = "info"

# 捕获输出
capture_output = True
enable_stdio_inheritance = True

# 安全: 不转发Django的HTTP_X_FORWARDED_FOR（由Nginx处理）
forwarded_allow_ips = "127.0.0.1"

# 预加载应用（PDF 处理场景关闭 preload，避免 fork 后线程/内存问题）
preload_app = False


def on_starting(server):
    """启动前创建日志目录"""
    os.makedirs(LOG_DIR, exist_ok=True)
