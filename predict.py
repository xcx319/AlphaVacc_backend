import logging
import os
import sys
import json
import re
import traceback
import datetime
import time

# 引入你的自定义模块
from Coach import Coach
from peptideMutGame import peptideMutGame as Game
from NNetwrapper import NNetWrapper as nn
from utils import *
from Search import Search

# 1. 设置日志
log = logging.getLogger(__name__)

# ==========================================
# 请确认文件名是否正确
MODEL_FILENAME = 'best.pth.tar'
# ==========================================

def emit(event_type, data):
    """向 stdout 输出一条 JSON 事件供 Node.js 解析"""
    msg = json.dumps({"event": event_type, **data}, ensure_ascii=False)
    print(msg, flush=True)

def read_peptides(directory, filename):
    filepath = os.path.join(directory, filename)
    sequences = []
    if os.path.exists(filepath):
        with open(filepath, 'r') as file:
            next(file)
            for line in file:
                sequence = line.strip()
                if len(sequence) == 9:
                    sequences.append(sequence)
    return sequences

def run_single_peptide(peptide, args, IEDBtargets, nnet_template, peptide_index, total_peptides):
    """对单条肽链执行优化，输出实时进度"""
    start_time = time.time()

    # 设置当前肽链
    args['startpeptide'] = peptide

    emit("peptide_start", {
        "peptide_index": peptide_index,
        "total": total_peptides,
        "initial_peptide": peptide
    })

    try:
        # 检查肽链是否已在 IEDB 目标数据库中（已知高亲和力肽链）
        already_known = peptide in IEDBtargets

        g = Game(args, IEDBtargets)
        nnet = nnet_template.__class__(g)

        if args.load_model:
            nnet.load_checkpoint(args.load_folder_file[0], args.load_folder_file[1])

        s = Search(g, nnet, args)

        updatingHistory = []

        # Step callback for real-time progress
        last_emitted_step = [0]  # use list for closure mutability
        def step_callback(step, current_seq, total_steps=None):
            # Throttle: emit every 1 step for NN mode, every 5 steps for MCTS mode
            interval = 1
            if step - last_emitted_step[0] >= interval or step == 1:
                last_emitted_step[0] = step
                # Count mutated positions vs original
                mut_count = sum(1 for a, b in zip(peptide, current_seq) if a != b) if len(current_seq) == len(peptide) else 0
                emit("mutation_step", {
                    "peptide_index": peptide_index,
                    "step": step,
                    "total_steps": total_steps,
                    "current_seq": current_seq,
                    "initial_seq": peptide,
                    "mutated_count": mut_count
                })

        if args.Use_MCTS:
            updatingHistory += s.executeEpisode(step_callback=step_callback)
        else:
            updatingHistory += s.predict_usingNN(optimizationSTEP=args.optimizationSTEP, step_callback=step_callback)

        elapsed = round(time.time() - start_time, 2)

        # 处理空结果的情况（肽链已在数据库中，游戏在第一步就结束了）
        if not updatingHistory:
            if already_known:
                result = {
                    "peptide_index": peptide_index,
                    "initial_peptide": peptide,
                    "final_peptide": peptide,
                    "final_score": 1.0,
                    "elapsed_seconds": elapsed,
                    "evolution_steps": 0,
                    "evolution_samples": [],
                    "note": "Peptide is already a known IEDB binder with high HLA affinity. No optimization needed."
                }
            else:
                result = {
                    "peptide_index": peptide_index,
                    "initial_peptide": peptide,
                    "final_peptide": peptide,
                    "final_score": None,
                    "elapsed_seconds": elapsed,
                    "evolution_steps": 0,
                    "evolution_samples": [],
                    "note": "Optimization ended immediately. The peptide may already satisfy the termination criteria."
                }
            emit("peptide_done", result)
            return result

        # 提取演化过程
        evolution = []
        for i, entry in enumerate(updatingHistory):
            seq_str = str(entry)
            m = re.search(r"'([A-Z]{5,})'", seq_str)
            if m:
                evolution.append(m.group(1))
            else:
                evolution.append(seq_str[:50])

        final_result_raw = updatingHistory[-1]
        final_seq = ""
        final_score = None
        raw_str = str(final_result_raw)
        m = re.search(r"'([A-Z]+)'", raw_str)
        if m:
            final_seq = m.group(1)
        else:
            final_seq = raw_str[:50]

        # 尝试提取分数
        if isinstance(final_result_raw, (list, tuple)) and len(final_result_raw) >= 3:
            try:
                final_score = float(final_result_raw[2])
            except (ValueError, TypeError):
                pass

        # 计算突变位点数
        mutated_sites = sum(1 for a, b in zip(peptide, final_seq) if a != b) if len(final_seq) == len(peptide) else None

        result = {
            "peptide_index": peptide_index,
            "initial_peptide": peptide,
            "final_peptide": final_seq,
            "final_score": final_score,
            "elapsed_seconds": elapsed,
            "evolution_steps": len(evolution),
            "mutated_sites": mutated_sites,
            "evolution_samples": evolution,
        }

        emit("peptide_done", result)
        return result

    except Exception as e:
        elapsed = round(time.time() - start_time, 2)
        error_msg = traceback.format_exc()
        sys.stderr.write(f"[Peptide {peptide_index}] Error processing {peptide}:\n{error_msg}\n")

        result = {
            "peptide_index": peptide_index,
            "initial_peptide": peptide,
            "final_peptide": "ERROR",
            "final_score": None,
            "elapsed_seconds": elapsed,
            "evolution_steps": 0,
            "evolution_samples": [],
            "note": f"Error: {str(e)}"
        }
        emit("peptide_done", result)
        return result


def main():
    try:
        # 接收参数
        input_json = sys.argv[1]
        input_data = json.loads(input_json)

        peptides_str = input_data.get('antigen', '')
        # 支持多条肽链，按换行分割
        peptides = [p.strip() for p in peptides_str.strip().split('\n') if p.strip() and not p.strip().startswith('>')]

        # 如果是FASTA格式，需要过滤掉 header 行
        if any(line.startswith('>') for line in peptides_str.strip().split('\n')):
            lines = peptides_str.strip().split('\n')
            peptides = []
            for line in lines:
                line = line.strip()
                if not line or line.startswith('>'):
                    continue
                peptides.append(line)

        # 从前端获取参数，使用默认值作为 fallback
        optimizationSTEP = int(input_data.get('optimizationSTEP', 50))
        numMCTSSims = int(input_data.get('numMCTSSims', 200))
        use_mcts = input_data.get('Use_MCTS', True)
        if isinstance(use_mcts, str):
            use_mcts = use_mcts.lower() == 'true'
        MaxIterinONEepisode = int(input_data.get('MaxIterinONEepisode', 200))
        T_init = float(input_data.get('T_init', 20))
        half_life = float(input_data.get('half_life', 500))
        max_mutation_sites = int(input_data.get('max_mutation_sites', 9))  # default 9 = all positions

        # =================================================================
        # 创建旧代码所依赖的日志文件
        # =================================================================
        timestamp = datetime.datetime.now().strftime('%Y%m%d%H%M%S')

        manual_file = f"Manualrecord-{timestamp}.txt"
        if not any(f.startswith("Manualrecord") for f in os.listdir('.')):
            with open(manual_file, 'w') as f:
                f.write(f"Manual record created for web request at {timestamp}\n")

        start_file = f"Startrecord-{timestamp}.txt"
        if not any(f.startswith("Startrecord") for f in os.listdir('.')):
            with open(start_file, 'w') as f:
                f.write(f"Start record created for web request at {timestamp}\n")

        # 配置 Args
        args = dotdict({
            'pep_length': 9,
            'res_type': 20,
            'numIters': 100,
            'numEps': 200,
            'tempThreshold': 15,
            'updateThreshold': 0.55,
            'maxlenOfQueue': 200000,
            'numMCTSSims': numMCTSSims,
            'arenaCompare': 10,
            'cpuct': 0.3,
            'checkpoint': './temp',
            'load_model': True,
            'load_folder_file': ('./temp', MODEL_FILENAME),
            'predict_directory': "./Predict_data/web_requests",
            'numItersForTrainExamplesHistory': 20,
            'MaxIterinONEepisode': MaxIterinONEepisode,
            'playtoend': 0.1,
            'mutation_rate': '3-1',
            'startpeptide': '',
            'refpeptidestring': None,
            'acceptedpeptide_dir': None,
            'acceptedpeptide_file': None,
            'half_life': half_life,
            'T_init': T_init,
            'refscore': None,
            'IEDBdir': './data/IEDB',
            'IEDBtargetdatabase': 'IEDB-target-9res.txt',
            'optimizationSTEP': optimizationSTEP,
            'Use_MCTS': use_mcts,
            'max_mutation_sites': max_mutation_sites,
            'force_optimize': True   # Keep optimizing even if startpeptide is already in IEDB database
        })

        # 加载数据
        IEDBtargets = read_peptides(args.IEDBdir, args.IEDBtargetdatabase)

        # 创建模板网络（用于获取类信息）
        args['startpeptide'] = peptides[0] if peptides else 'AAAAAAAAA'
        g_template = Game(args, IEDBtargets)
        nnet_template = nn(g_template)

        emit("job_info", {
            "total_peptides": len(peptides),
            "peptides": peptides,
            "params": {
                "optimizationSTEP": optimizationSTEP,
                "numMCTSSims": numMCTSSims,
                "Use_MCTS": use_mcts,
                "MaxIterinONEepisode": MaxIterinONEepisode,
                "T_init": T_init,
                "half_life": half_life,
                "max_mutation_sites": max_mutation_sites
            }
        })

        all_results = []
        total_start = time.time()

        for idx, pep in enumerate(peptides):
            result = run_single_peptide(pep, args, IEDBtargets, nnet_template, idx + 1, len(peptides))
            all_results.append(result)

        total_elapsed = round(time.time() - total_start, 2)

        # 输出最终汇总
        emit("job_complete", {
            "status": "success",
            "total_peptides": len(peptides),
            "total_elapsed_seconds": total_elapsed,
            "results": all_results
        })

    except Exception as e:
        sys.stderr.write("\n============= PYTHON TRACEBACK =============\n")
        traceback.print_exc(file=sys.stderr)
        sys.stderr.write("============================================\n")

        emit("job_complete", {"status": "error", "message": str(e)})


if __name__ == "__main__":
    main()