# AlphaVacc Backend Microservice

## 概述

AlphaVacc 后端计算微服务，从主网站服务器 (Server A) 分离出来，部署在拥有足够计算资源的内网服务器 (Server B) 上。

## 目录结构

```
Backend/
├── app.py                      # Flask 微服务入口
├── config.py                   # 配置文件
├── run.sh                      # 启动脚本
├── requirements.txt            # Python 依赖
├── README.md                   # 本文件
├── predict.py                  # AlphaVacc 预测入口
├── Coach.py                    # 训练教练
├── Game.py                     # 游戏基类
├── Search.py                   # 搜索算法
├── MCTS_mut.py                 # MCTS 突变算法
├── Arena.py                    # 竞技场
├── NeuralNet.py                # 神经网络基类
├── NNetwrapper.py              # 神经网络封装
├── peptideMutGame.py           # 肽链突变游戏
├── peptideMutLogic.py          # 肽链突变逻辑
├── peptideMutNNet.py           # 肽链突变神经网络
├── peptideMutNNet_assist.py    # 辅助功能
├── Score.py                    # 评分函数
├── addition_func.py            # 附加函数
├── arg_parse.py                # 参数解析
├── main.py                     # 原始主入口（训练用）
├── utils.py                    # 工具函数
├── pretrain_state_dict.0.pkl   # 预训练权重
├── data/
│   └── IEDB/
│       └── IEDB-target-9res.txt    # IEDB 数据库
├── temp/
│   ├── checkpoint_13.pth.tar       # 模型检查点
│   ├── best.pth.tar
│   └── ...
└── jobs/                       # 任务结果存储（运行时生成）
```

## 部署步骤

### 1. 传输到 Server B

```bash
scp -P 606 -r Institution-of-Quantitative-Biology-Zhejiang-University/Backend xucx@10.77.14.60:/home/xucx/data/
```

### 2. 在 Server B 上安装依赖

```bash
cd /home/xucx/data/Backend
pip install -r requirements.txt
```

### 3. 启动服务

```bash
# 开发模式
bash run.sh

# 生产模式（使用 gunicorn）
bash run.sh prod
```

### 4. 配置环境变量（可选）

```bash
export ALPHAVACC_HOST=0.0.0.0       # 监听地址
export ALPHAVACC_PORT=5000          # 监听端口
export ALPHAVACC_API_KEY=your-key   # API 密钥
```

### 5. 使用 systemd 守护进程（推荐）

创建 `/etc/systemd/system/alphavacc.service`：

```ini
[Unit]
Description=AlphaVacc Backend Service
After=network.target

[Service]
Type=simple
User=xucx
WorkingDirectory=/home/xucx/data/Backend
ExecStart=/bin/bash run.sh prod
Restart=always
RestartSec=5
Environment=ALPHAVACC_PORT=5000

[Install]
WantedBy=multi-user.target
```

然后：
```bash
sudo systemctl daemon-reload
sudo systemctl enable alphavacc
sudo systemctl start alphavacc
```

### 6. 验证服务

```bash
curl http://10.77.14.60:5000/api/health
# 应返回: {"status": "ok", "service": "alphavacc-backend"}
```

## API 接口

| 端点 | 方法 | 说明 |
|---|---|---|
| `/api/health` | GET | 健康检查 |
| `/api/predict` | POST | 提交预测任务，返回 `{ status, jobId }` |
| `/api/stream?id=xxx` | GET | SSE 实时进度事件流 |
| `/api/job?id=xxx` | GET | 查询任务状态 JSON |
| `/api/result?id=xxx` | GET | 获取完整结果（用于下载） |

## Server A 配置

在 Server A 的环境变量中设置后端地址：

```bash
export ALPHAVACC_BACKEND=http://10.77.14.60:5000
```

如果启用了 API Key：
```bash
export ALPHAVACC_API_KEY=your-key
```
