# -----------------------------------------------------------------------------
# Backend/config.py
# -----------------------------------------------------------------------------
# AlphaVacc Backend Microservice Configuration
# -----------------------------------------------------------------------------

import os

# 服务监听配置
HOST = os.environ.get('ALPHAVACC_HOST', '0.0.0.0')
PORT = int(os.environ.get('ALPHAVACC_PORT', 5000))

# API 密钥（可选，用于内网安全验证）
# 在 Server A 的环境变量中也需要配置相同的 key
API_KEY = os.environ.get('ALPHAVACC_API_KEY', '')

# AlphaVacc Python 代码目录（相对于 Backend 根目录）
BASE_DIR = os.path.dirname(os.path.abspath(__file__))

# 任务存储目录
JOBS_DIR = os.path.join(BASE_DIR, 'jobs')

# 模型检查点目录
CHECKPOINT_DIR = os.path.join(BASE_DIR, 'temp')

# IEDB 数据目录
IEDB_DIR = os.path.join(BASE_DIR, 'data', 'IEDB')

# 事件缓冲清理时间（秒）
EVENT_BUFFER_TTL = 120
