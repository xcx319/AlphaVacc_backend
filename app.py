#!/usr/bin/env python3
# -----------------------------------------------------------------------------
# Backend/app.py
# -----------------------------------------------------------------------------
# AlphaVacc Backend Microservice
# 提供 REST API + SSE 事件流，供 Server A (Node.js) 代理调用
#
# Endpoints:
#   POST /api/predict       — 提交预测任务，返回 jobId
#   GET  /api/stream?id=xxx — SSE 实时进度推送
#   GET  /api/job?id=xxx    — 查询任务状态 JSON
#   GET  /api/result?id=xxx — 获取完整结果 JSON（供 Server A 生成下载文件）
#   GET  /api/health        — 健康检查
# -----------------------------------------------------------------------------

import json
import os
import sys
import time
import threading
import logging
from subprocess import Popen, PIPE

from flask import Flask, request, jsonify, Response

import config

# ---------------------------------------------------------------------------
# 初始化
# ---------------------------------------------------------------------------
app = Flask(__name__)

logging.basicConfig(
    level=logging.INFO,
    format='[%(asctime)s] %(levelname)s %(message)s',
    datefmt='%Y-%m-%d %H:%M:%S'
)
log = logging.getLogger('alphavacc-backend')

# 确保目录存在
os.makedirs(config.JOBS_DIR, exist_ok=True)

# 内存中保存正在运行的 job 的 SSE 事件缓冲
# { jobId: [event_dict, ...] }
job_event_buffers = {}
# 正在运行的子进程  { jobId: Popen }
job_processes = {}
# 线程锁（多任务并发安全）
buffer_lock = threading.Lock()


# ---------------------------------------------------------------------------
# 中间件：API Key 验证（如果配置了的话）
# ---------------------------------------------------------------------------
@app.before_request
def check_api_key():
    if config.API_KEY:
        key = request.headers.get('X-API-Key', '')
        if key != config.API_KEY:
            return jsonify({'status': 'error', 'message': 'Unauthorized'}), 401


# ---------------------------------------------------------------------------
# GET /api/health  — 健康检查
# ---------------------------------------------------------------------------
@app.route('/api/health', methods=['GET'])
def health():
    return jsonify({'status': 'ok', 'service': 'alphavacc-backend'})


# ---------------------------------------------------------------------------
# POST /api/predict  — 提交预测任务
# ---------------------------------------------------------------------------
@app.route('/api/predict', methods=['POST'])
def predict():
    data = request.get_json(force=True)

    antigen = data.get('antigen', '').strip()
    if not antigen:
        return jsonify({'status': 'error', 'message': 'Antigen sequence is required.'}), 400

    # 生成唯一 Job ID
    job_id = str(int(time.time() * 1000)) + '-' + str(int.from_bytes(os.urandom(2), 'big') % 1000)
    job_file = os.path.join(config.JOBS_DIR, f'{job_id}.json')

    # 写入初始状态
    initial_status = {
        'status': 'processing',
        'submittedAt': time.strftime('%Y-%m-%dT%H:%M:%S'),
        'antigen': antigen,
        'events': []
    }
    with open(job_file, 'w') as f:
        json.dump(initial_status, f)

    # 初始化事件缓冲
    with buffer_lock:
        job_event_buffers[job_id] = []

    # 构造传给 predict.py 的 JSON 参数
    input_data = json.dumps({
        'antigen': antigen,
        'optimizationSTEP': int(data.get('optimizationSTEP', 50)),
        'numMCTSSims': int(data.get('numMCTSSims', 200)),
        'Use_MCTS': data.get('Use_MCTS', True),
        'MaxIterinONEepisode': int(data.get('MaxIterinONEepisode', 200)),
        'max_mutation_sites': int(data.get('max_mutation_sites', 9)),
        'T_init': float(data.get('T_init', 20)),
        'half_life': float(data.get('half_life', 500))
    }, ensure_ascii=False)

    # 在后台线程中启动 Python 预测进程
    thread = threading.Thread(
        target=_run_prediction,
        args=(job_id, job_file, input_data),
        daemon=True
    )
    thread.start()

    log.info(f'[Job {job_id}] Prediction task submitted')
    return jsonify({'status': 'submitted', 'jobId': job_id})


def _run_prediction(job_id, job_file, input_data):
    """在后台线程中执行 predict.py 并收集 stdout 事件"""
    try:
        proc = Popen(
            [sys.executable, 'predict.py', input_data],
            stdout=PIPE,
            stderr=PIPE,
            cwd=config.BASE_DIR
        )

        # 记录子进程以支持取消
        with buffer_lock:
            job_processes[job_id] = proc

        python_error = ''

        # 逐行读取 stdout
        for raw_line in iter(proc.stdout.readline, b''):
            line = raw_line.decode('utf-8', errors='replace').strip()
            if not line:
                continue
            try:
                evt = json.loads(line)
                with buffer_lock:
                    buf = job_event_buffers.get(job_id)
                    if buf is not None:
                        buf.append(evt)

                # 最终完成事件 → 写入文件
                if evt.get('event') == 'job_complete':
                    final_result = {'status': evt.get('status', 'success'), **evt}
                    with open(job_file, 'w') as f:
                        json.dump(final_result, f, ensure_ascii=False)
            except json.JSONDecodeError:
                pass  # 非 JSON 行忽略

        # 读取 stderr
        stderr_data = proc.stderr.read()
        if stderr_data:
            python_error = stderr_data.decode('utf-8', errors='replace')

        proc.wait()
        code = proc.returncode
        log.info(f'[Job {job_id}] Python finished with code: {code}')

        # 清理子进程记录；如果已被 cancel 端点移除，说明是用户取消，不覆盖状态
        with buffer_lock:
            was_cancelled = job_id not in job_processes
            job_processes.pop(job_id, None)

        if was_cancelled:
            log.info(f'[Job {job_id}] Process was cancelled by user, skipping error handling')
        elif code != 0 or 'Traceback' in python_error:
            error_result = {
                'status': 'error',
                'event': 'job_complete',
                'message': python_error or 'Unknown Error'
            }
            with open(job_file, 'w') as f:
                json.dump(error_result, f, ensure_ascii=False)
            with buffer_lock:
                buf = job_event_buffers.get(job_id)
                if buf is not None:
                    buf.append(error_result)

    except Exception as e:
        log.error(f'[Job {job_id}] Failed to start prediction: {e}')
        with buffer_lock:
            job_processes.pop(job_id, None)
        error_result = {
            'status': 'error',
            'event': 'job_complete',
            'message': f'Failed to start prediction process: {str(e)}'
        }
        with open(job_file, 'w') as f:
            json.dump(error_result, f, ensure_ascii=False)
        with buffer_lock:
            buf = job_event_buffers.get(job_id)
            if buf is not None:
                buf.append(error_result)

    # 延迟清理缓冲
    def cleanup():
        time.sleep(config.EVENT_BUFFER_TTL)
        with buffer_lock:
            job_event_buffers.pop(job_id, None)
        log.info(f'[Job {job_id}] Event buffer cleaned up')

    threading.Thread(target=cleanup, daemon=True).start()


# ---------------------------------------------------------------------------
# POST /api/cancel  — 取消正在执行的任务
# ---------------------------------------------------------------------------
@app.route('/api/cancel', methods=['POST'])
def cancel_job():
    data = request.get_json(force=True)
    job_id = data.get('id', '').strip()
    if not job_id:
        return jsonify({'status': 'error', 'message': 'Missing Job ID'}), 400

    with buffer_lock:
        proc = job_processes.pop(job_id, None)
        buf = job_event_buffers.get(job_id)

    if proc is None:
        return jsonify({'status': 'error', 'message': 'Job not found or already finished'}), 404

    # 终止子进程
    try:
        proc.kill()
        log.info(f'[Job {job_id}] Process killed by user cancel')
    except Exception as e:
        log.warning(f'[Job {job_id}] Failed to kill process: {e}')

    # 写入取消状态
    cancel_event = {
        'event': 'job_complete',
        'status': 'cancelled',
        'message': 'Task cancelled by user.'
    }
    with buffer_lock:
        if buf is not None:
            buf.append(cancel_event)

    job_file = os.path.join(config.JOBS_DIR, f'{job_id}.json')
    try:
        with open(job_file, 'w') as f:
            json.dump(cancel_event, f, ensure_ascii=False)
    except Exception:
        pass

    return jsonify({'status': 'cancelled', 'jobId': job_id})


# ---------------------------------------------------------------------------
# GET /api/stream?id=xxx  — SSE 实时进度推送
# ---------------------------------------------------------------------------
@app.route('/api/stream', methods=['GET'])
def stream():
    job_id = request.args.get('id', '')
    if not job_id:
        return jsonify({'status': 'error', 'message': 'Missing Job ID'}), 400

    def generate():
        sent_index = 0
        while True:
            with buffer_lock:
                buf = job_event_buffers.get(job_id)
                if buf is not None:
                    pending = buf[sent_index:]
                else:
                    pending = None

            if pending is None:
                # 缓冲已清理，尝试从文件读取最终结果
                job_file = os.path.join(config.JOBS_DIR, f'{job_id}.json')
                if os.path.exists(job_file):
                    try:
                        with open(job_file, 'r') as f:
                            content = json.load(f)
                        if content.get('status') != 'processing':
                            yield f"data: {json.dumps(content, ensure_ascii=False)}\n\n"
                    except Exception:
                        pass
                return  # 结束 SSE 流

            for evt in pending:
                yield f"data: {json.dumps(evt, ensure_ascii=False)}\n\n"
                sent_index += 1
                if evt.get('event') == 'job_complete':
                    return  # 任务完成，结束 SSE 流

            time.sleep(0.5)

    return Response(
        generate(),
        mimetype='text/event-stream',
        headers={
            'Cache-Control': 'no-cache',
            'Connection': 'keep-alive',
            'X-Accel-Buffering': 'no'  # 防止 Nginx 缓冲 SSE
        }
    )


# ---------------------------------------------------------------------------
# GET /api/job?id=xxx  — 查询任务状态
# ---------------------------------------------------------------------------
@app.route('/api/job', methods=['GET'])
def get_job():
    job_id = request.args.get('id', '')
    if not job_id:
        return jsonify({'status': 'error', 'message': 'Missing Job ID'}), 400

    job_file = os.path.join(config.JOBS_DIR, f'{job_id}.json')
    if not os.path.exists(job_file):
        return jsonify({'status': 'error', 'message': 'Job not found'}), 404

    try:
        with open(job_file, 'r') as f:
            content = json.load(f)
        return jsonify(content)
    except Exception:
        return jsonify({'status': 'error', 'message': 'Error reading job file'}), 500


# ---------------------------------------------------------------------------
# GET /api/result?id=xxx  — 获取完整结果（供 Server A 生成下载文件）
# ---------------------------------------------------------------------------
@app.route('/api/result', methods=['GET'])
def get_result():
    job_id = request.args.get('id', '')
    if not job_id:
        return jsonify({'status': 'error', 'message': 'Missing Job ID'}), 400

    job_file = os.path.join(config.JOBS_DIR, f'{job_id}.json')
    if not os.path.exists(job_file):
        return jsonify({'status': 'error', 'message': 'Job not found'}), 404

    try:
        with open(job_file, 'r') as f:
            content = json.load(f)
        if content.get('status') != 'success' or not content.get('results'):
            return jsonify({'status': 'error', 'message': 'Results not ready yet.'}), 400
        return jsonify(content)
    except Exception:
        return jsonify({'status': 'error', 'message': 'Error reading result file'}), 500


# ---------------------------------------------------------------------------
# 入口
# ---------------------------------------------------------------------------
if __name__ == '__main__':
    log.info(f'AlphaVacc Backend starting on {config.HOST}:{config.PORT}')
    app.run(host=config.HOST, port=config.PORT, debug=False, threaded=True)
