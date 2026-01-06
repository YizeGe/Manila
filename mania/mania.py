import random
import time
# === DeepSeek AI 配置 ===
DEEPSEEK_API_KEY = "sk-1682539c1ccc445d929e3b8418a2b86b"
DEEPSEEK_API_URL = "https://api.deepseek.com/chat/completions"

try:
    import requests
except ImportError:
    requests = None

# --- 游戏配置数据 ---
# 定义商品及其进港后的总收益 (参考原版桌游数值)
GOODS_CONFIG = {
    "玉石": 36,
    "人参": 30,
    "红绸缎": 30,
    "肉豆蔻": 24
}

# 船上位置的成本配置
# 标准马尼拉规则：玉石船4个位置[3,4,5,6]，其他货物船3个位置[3,4,5]
JADE_BOAT_SEAT_COSTS = [3, 4, 5, 6]
OTHER_BOAT_SEAT_COSTS = [3, 4, 5]


# ========== AI 玩家预设类 ==========
class AIPlayerPreset:
    def __init__(self, name, personality):
        self.name = name
        self.personality = personality

        # 行为参数
        self.risk_tolerance = 0.5
        self.ev_threshold = 0
        self.prob_threshold = 0.5
        self.prefers_certainty = False
        self.prefers_blocking = False

        # 可见信息控制
        self.visibility = {
            "other_players_choices": False,
            "all_stocks_public": False,
            "expected_values": True
        }

        self._init_personality()

    def _init_personality(self):
        if self.personality == "opportunist":
            self.risk_tolerance = 0.3
            self.ev_threshold = 3
            self.prob_threshold = 0.9
            self.prefers_certainty = True
            self.visibility["other_players_choices"] = True

        elif self.personality == "aggressive":
            self.risk_tolerance = 0.8
            self.ev_threshold = 0
            self.prob_threshold = 0.5
            self.visibility["other_players_choices"] = True

        elif self.personality == "risk_averse":
            self.risk_tolerance = 0.1
            self.ev_threshold = 5
            self.prob_threshold = 0.95
            self.prefers_certainty = True

        elif self.personality == "strategist":
            self.risk_tolerance = 0.4
            self.ev_threshold = 2
            self.prob_threshold = 0.8
            self.prefers_blocking = True
            self.visibility["other_players_choices"] = True
            self.visibility["all_stocks_public"] = True


class Player:
    def __init__(self, name, is_ai=False, personality="human"):
        self.name = name
        self.money = 30  # 初始资金
        
        self.workers = 0 
        self.is_governor = False
        self.insurance_spots = []  # 保险位置列表
        self.pirate_loot = 0       # 海盗掠夺金额累计
        self.is_ai = is_ai
        self.personality = personality
        self.stocks = {}   # { commodity_name: count }
        # 本轮是否放弃收益（PASS 惩罚）
        self.forfeit_round_profit = False
        self.ai_preset = None  # AI 预设（仅AI玩家赋值）

class Boat:
    def __init__(self, name, profit_value):
        self.name = name
        self.profit_value = profit_value # 该船进港后的收益
        self.position = 0 # 0是起点，13是进港
        self.has_arrived = False
        self.is_wrecked = False

    def move(self, steps):
        if self.has_arrived or self.is_wrecked:
            return
        self.position += steps
        # 进港判定: 必须大于13才算进港
        if self.position > 13:
            self.has_arrived = True
        elif self.position == 13:
            # 13格正好，被海盗掠夺
            self.position = 13
            self.has_arrived = False

class GameSpot:
    """代表棋盘上的某一个具体格子"""
    def __init__(self, name, cost, reward, condition_type, related_boat=None, specific_requirement=None):
        self.name = name
        self.cost = cost
        self.reward = reward # 这是一个基础值，如果是船，会使用 boat.profit_value
        self.condition_type = condition_type 
        # condition_type: 'boat_arrive', 'port', 'shipyard', 'insurance'
        self.related_boat = related_boat
        self.specific_requirement = specific_requirement # 例如港口需要几艘船
        self.occupied_by = None # 现在每个Spot只对应一个位置，所以是单个Player或None

class ManilaGame:
    def get_rules_primer(self):
        return (
            "Core rules you MUST understand:\n"
            "\n"
            "1. Game goal:\n"
            "- Maximize your final money at game end and stop the others from earning money.\n"
            "\n"
            "2. Boats and movement:\n"
            "- Each round has exactly 3 dice rolls.\n"
            "- Boats start at a position set by the Governor.\n"
            "- A boat arrives ONLY if its final position > 13.\n"
            "- If a boat stops EXACTLY at 13 after all dice rolls, it does NOT arrive.\n"
            "\n"
            "3. Boat investment (ship positions):\n"
            "- Multiple players can invest in the same boat.\n"
            "- If a boat arrives, its total value is SPLIT EVENLY among all players on that boat.\n"
            "- Therefore, the more players already on a boat, the lower your personal payoff.\n"
            "\n"
            "4. Pirate:\n"
            "- Pirate triggers ONLY after all 3 dice rolls.\n"
            "- Pirate gains ALL value of boats that stop EXACTLY at position 13.\n"
            "- If no boat stops at 13, pirate gains nothing.\n"
            "- Pirate positions cost money and are risky.\n"
            "\n"
            "5. Ports:\n"
            "- Ports pay fixed rewards if enough boats arrive.\n"
            "- Insurance must pay port rewards to port owners if ports succeed.\n"
            "\n"
            "6. Insurance:\n"
            "- Insurance has no cost and gives +10 immediately.\n"
            "- If any occupied port succeeds, insurance pays those rewards.\n"
            "- Insurance profit depends on how many ports are occupied.\n"
            "\n"
            "7. EV (Expected Value):\n"
            "- EV is an estimate, not a guarantee.\n"
            "- High EV with low probability means high risk.\n"
            "\n"
            "8. Passing:\n"
            "- PASS is allowed and sometimes optimal.\n"
            "- If you PASS, you'll lose potential benefit\n"
            "9. Stocks (VERY IMPORTANT):\n"
            "- Each commodity has a public stock price.\n"
            "- When a ship of that commodity arrives, its stock price increases.\n"
            "- Stocks are worth their final market price at game end.\n"
            "- Governor can influence stock prices by choosing which goods are shipped.\n"
            "- Choosing goods that you own stocks of is a powerful long-term strategy.\n"
            "- Smart players consider BOTH short-term cash and long-term stock growth.\n"
            "10. Stock limit:\n"
            "- Each commodity has at most 4 stocks in the entire game.\n"
            "- If all stocks of a commodity are taken, no more can be bought.\n"
            "\n"
            "11. Game end:\n"
            "- The game ends immediately when any stock reaches a value of 30.\n"
        )

    def __init__(self):
        # === 股票市场初始化（必须在任何使用之前）===
        self.market = {
            "Jade": 0,
            "Silk": 0,
            "Ginseng": 0,
            "Nutmeg": 0
        }
        # --- 股票数量上限 ---
        self.stock_limit = {c: 4 for c in self.market.keys()}
        self.market_end_value = 30
        # --- 股票价格阶梯（加速版） ---
        self.market_steps = [0, 5, 10, 20, 30]
        # --- 其他核心属性初始化 ---
        self.round_num = 1
        self.active_goods = [] # 存储当前轮次的货物名称
        self.governor = None
        self.dice_rounds_left = 3 
        self.spots = []
        self.boats = []
        # 记录每种货物累计进港次数
        self.goods_arrival_count = {g: 0 for g in GOODS_CONFIG}
        self.game_log = []  # list of dicts
        # ==== 支持真人+AI 玩家 ====
        while True:
            try:
                n = int(input("请输入真人玩家数量（0–4）：").strip())
                if 0 <= n <= 4:
                    break
                else:
                    print("请输入 0 到 4 之间的数字。")
            except Exception:
                print("请输入有效数字。")
        # ==== 是否显示预期收益（EV）开关 ====
        show_ev_input = input("是否显示预期收益？(y/n)：").strip()
        self.show_ev = (show_ev_input.lower() == "y")

        self.players = []
        # AI personality 分配顺序
        ai_personality_list = ["risk_averse", "balanced", "aggressive", "opportunist"]
        for i in range(n):
            self.players.append(Player(f"玩家{i+1}", is_ai=False, personality="human"))
        for i in range(n, 4):
            ai_idx = i - n
            personality = ai_personality_list[ai_idx] if ai_idx < len(ai_personality_list) else "balanced"
            p = Player(f"DeepSeek AI{i+1}", is_ai=True, personality=personality)
            p.ai_preset = AIPlayerPreset(p.name, p.personality)
            self.players.append(p)
        # 为真人玩家也补充 ai_preset 字段（可选，防止属性缺失，非AI为None）
        for p in self.players:
            if p.is_ai and not hasattr(p, 'ai_preset'):
                p.ai_preset = AIPlayerPreset(p.name, p.personality)
    # ========== AI 可见世界裁剪 ==========
    def build_ai_input_view(self, player):
        preset = player.ai_preset
        view = {}

        view["round"] = self.round_num
        view["available_actions"] = self.get_available_positions(player)

        # 历史选择
        if preset and preset.visibility["other_players_choices"]:
            view["previous_choices"] = getattr(self, "game_log", None)
        else:
            view["previous_choices"] = "hidden"

        # 股票信息
        if preset and preset.visibility["all_stocks_public"]:
            view["stocks"] = self.market.copy()
        else:
            view["stocks"] = player.stocks.copy()

        # 总督竞标历史
        view["governor_bids"] = [
            log for log in getattr(self, "game_log", []) if log.get("event") == "governor_bid"
        ] if hasattr(self, "game_log") else []

        return view

    # ========== AI 可用位置生成 ==========
    def get_available_positions(self, player):
        actions = []
        for idx, spot in enumerate(self.spots):
            if spot.occupied_by is None and player.money >= spot.cost:
                ev, prob, pot_reward, is_guaranteed = self.calculate_ev_with_guaranteed(spot)
                actions.append({
                    "id": idx,
                    "name": spot.name,
                    "cost": spot.cost,
                    "expected_gain": ev,
                    "success_probability": prob,
                    "is_guaranteed": is_guaranteed,
                    "spot": spot
                })
        return actions

    # ========== 统一 AI 决策入口 ==========
    def build_decision_explanation(self, player, chosen, actions, stage):
        """
        根据 AI 性格，对已经发生的选择进行“后验解释”
        stage: forced / confidence / fallback
        """
        preset = player.ai_preset
        p = preset.personality if preset else "unknown"

        lines = []
        lines.append(f"{player.name} · {p}")

        # 1. 决策阶段说明
        if stage == "forced":
            lines.append("I detected a guaranteed profit opportunity.")
        elif stage == "confidence":
            lines.append("I focused on high-confidence outcomes.")
        else:
            lines.append("No safe option detected. I compared expected values.")

        # 2. 说明为什么选择这个
        lines.append(
            f"Chosen: {chosen['name']} "
            f"(EV={chosen['expected_gain']:.1f}, "
            f"Prob={chosen['success_probability']:.2f})"
        )

        # 3. 拒绝的选项（最多两个）
        rejected = sorted(
            [a for a in actions if a != chosen],
            key=lambda a: a.get("expected_gain", 0),
            reverse=True
        )[:2]

        for r in rejected:
            lines.append(
                f"Rejected {r['name']}: "
                f"EV={r['expected_gain']:.1f}, "
                f"Prob={r['success_probability']:.2f}"
            )

        # 4. 性格化总结
        if p == "opportunist":
            lines.append("Passing here would be a mistake.")
        elif p == "risk_averse":
            lines.append("High probability matters more than raw EV.")
        elif p == "aggressive":
            lines.append("The upside is worth the risk.")
        elif p == "strategist":
            lines.append("This move aligns with long-term positioning.")
        else:
            lines.append("This was the most reasonable option.")

        return lines

    def print_ai_dialogue(self, lines):
        width = 60
        print("\n┌" + "─" * (width - 2) + "┐")
        for line in lines:
            print("│ " + line.ljust(width - 4) + " │")
        print("└" + "─" * (width - 2) + "┘\n")

    def ai_choose_action(self, player):
        preset = player.ai_preset
        view = self.build_ai_input_view(player)
        actions = view["available_actions"]
        if not actions:
            return None
        # —— 规则级确定套利（不依赖 prompt）——
        forced = [
            a for a in actions
            if a.get("is_guaranteed") and a.get("expected_gain", 0) > 0
        ]
        if forced:
            forced.sort(key=lambda a: a["expected_gain"], reverse=True)
            chosen = forced[0]

            explanation = self.build_decision_explanation(
                player, chosen, actions, stage="forced"
            )
            self.print_ai_dialogue(explanation)

            return chosen
        # —— 高置信套利（性格驱动）——
        candidates = []
        for a in actions:
            ev = a.get("expected_gain", 0)
            prob = a.get("success_probability", 0)
            if preset and ev >= preset.ev_threshold and prob >= preset.prob_threshold:
                candidates.append(a)
        if candidates:
            candidates.sort(key=lambda a: a["expected_gain"], reverse=True)
            chosen = candidates[0]

            explanation = self.build_decision_explanation(
                player, chosen, actions, stage="confidence"
            )
            self.print_ai_dialogue(explanation)

            return chosen
        # —— 兜底：选 EV 最大的（不允许 PASS）——
        chosen = max(actions, key=lambda a: a.get("expected_gain", 0))

        explanation = self.build_decision_explanation(
            player, chosen, actions, stage="fallback"
        )
        self.print_ai_dialogue(explanation)

        return chosen
        # (这些属性已在 __init__ 前面初始化，移除此处重复)
    # --- AI Prompt 构造与 personality 描述 ---
    def build_ai_prompt(self, player, context_type, options):
        """
        player: Player对象
        context_type: governor_auction / choose_goods / set_boat_position / worker_placement
        options: dict, 各context自定义
        返回: prompt string
        """
        # 固定 personality 描述
        personality_map = {
            "risk_averse": "prefers high probability outcomes and avoids volatility.",
            "balanced": "balances expected value and probability, avoids extreme risks.",
            "aggressive": "seeks high upside even with low probability. But remeber never spend all your money in governor auction.",
            "opportunist": "reads other players’ actions carefully, follows strong signals, blocks opponents, and exploits situations created by others.",
            "human": "no fixed personality"
        }
        desc = personality_map.get(player.personality, "")
        prompt_lines = []
        prompt_lines.append(f"You are playing the board game Manila")
        prompt_lines.append(self.get_rules_primer())
        prompt_lines.append(f"You are player {player.name} with personality {player.personality}: {desc}")
        # --- 历史选择记录（本轮之前所有选择） ---
        prompt_lines.append("Previous player actions this round:")
        recent_actions = [
            log for log in self.game_log
            if log.get("round") == self.round_num and "spot_name" in log
        ]
        if recent_actions:
            for act in recent_actions:
                prompt_lines.append(
                    f"- {act['player']} chose {act['spot_name']}"
                )
        else:
            prompt_lines.append("- No actions yet this round.")
        # --- 股票市场信息限制：仅显示规则+自己股票 ---
        prompt_lines.append(
            "Stock rules reminder:\n"
            "- Stock prices increase when ships arrive.\n"
            "- Game ends immediately when any stock reaches 30.\n"
            "- You can only see YOUR OWN stocks.\n"
        )
        owned = ", ".join([f"{k}×{v}" for k, v in player.stocks.items()])
        prompt_lines.append(f"Your owned stocks: {owned if owned else 'none'}")
        prompt_lines.append(
            "Reminder: As Governor, you can select goods that increase the value of stocks you own."
        )
        if context_type == "governor_auction":
            prompt_lines.append(
                "Governor auction is public information. "
                "Bids reveal intentions and long-term strategies."
            )
            # options: {highest_bid, money}
            prompt_lines.append(f"Governor election auction. Current highest bid: ${options.get('highest_bid',0)}.")
            prompt_lines.append(f"Your money: ${options.get('money',0)}")
            prompt_lines.append(f"Your personality: {desc}")
            prompt_lines.append("What is your bid? (Enter an integer higher than current highest bid, or PASS)")
            prompt_lines.append("Return ONLY a number or PASS, no explanation.")
        elif context_type == "choose_goods":
            # options: {goods: [(idx, name, value)]}
            prompt_lines.append("Governor chooses 3 goods for this round from the following list (no duplicates):")
            for idx, name, val in options.get("goods", []):
                prompt_lines.append(f"{idx}: {name} (${val})")
            prompt_lines.append(f"Your money: ${player.money}")
            prompt_lines.append(f"Describe your personality: {desc}")
            prompt_lines.append("Return ONLY three different numbers (indices), space/comma separated, no explanation.")
        elif context_type == "set_boat_position":
            # options: {boats: [(name, maxval)], total}
            prompt_lines.append("Set initial positions for 3 boats. Distribute 9 points in total, each boat 0-5, sum=9.")
            for idx, (name, maxval) in enumerate(options.get("boats", [])):
                prompt_lines.append(f"{idx}: {name} (max 5)")
            prompt_lines.append(f"Your money: ${player.money}")
            prompt_lines.append(f"Describe your personality: {desc}")
            prompt_lines.append("Return ONLY three non-negative integers (sum=9, each ≤5), space/comma separated, no explanation.")
        elif context_type == "worker_placement":
            # options: {round, placement, spots: [(id, name, cost, ev, prob)]}
            prompt_lines.append(f"Worker placement phase. Round {options.get('round',1)}, placement #{options.get('placement',1)}")
            prompt_lines.append("Available spots:")
            for s in options.get("spots", []):
                prompt_lines.append(f"{s[0]} | {s[1]} | Cost={s[2]}")
            prompt_lines.append(f"Your money: ${player.money}")
            prompt_lines.append(f"Describe your personality: {desc}")
            prompt_lines.append("Return ONLY the ID number or PASS, no explanation.")
            prompt_lines.append(
                "Personality reminder:\n"
                "- Opportunists should follow strong signals and block others.\n"
                "- Risk-averse players prefer ports and shipyards.\n"
                "- Aggressive players may pursue pirates or crowded ships."
            )
            prompt_lines.append(
                "Important rule:\n"
                "- If you choose PASS, you will forfeit ALL profits this round.\n"
                "- This includes ship dividends, port income, insurance, and pirate rewards.\n"
                "- Passing is a serious strategic sacrifice."
            )
            # --- Opportunist arbitrage lock prompt constraint ---
            if player.personality == "opportunist":
                prompt_lines.append(
                    "Hard constraint:\n"
                    "- If a guaranteed profit exists, you must act.\n"
                    "- If an action has ≥95% success probability and clear positive value, passing is a mistake.\n"
                    "- PASS is only acceptable when no profitable or high-confidence opportunity exists."
                )
        else:
            prompt_lines.append("Unknown context.")
        return "\n".join(prompt_lines)

    def ai_choose_spot(self, player):
        # 构造所有可选 spot 及数据
        available = []
        for idx, spot in enumerate(self.spots):
            if spot.occupied_by is None:
                ev, prob, pot_reward, is_guaranteed = self.calculate_ev_with_guaranteed(spot)
                available.append({
                    "id": idx,
                    "name": spot.name,
                    "cost": spot.cost,
                    "ev": ev,
                    "prob": prob,
                    "is_guaranteed": is_guaranteed
                })
        # pass 选项
        pass_id = len(self.spots)
        # 构造 prompt
        prompt_lines = []
        prompt_lines.append("You are playing the board game Manila as a rational but risk-aware player.\n")
        prompt_lines.append("Rules summary:")
        prompt_lines.append("- You want to maximize your final money.")
        prompt_lines.append("- EV is expected value, not guaranteed.")
        prompt_lines.append("- Costs are paid immediately.")
        prompt_lines.append("- You may choose PASS.\n")
        prompt_lines.append("Available actions:")
        for opt in available:
            prompt_lines.append(f"{opt['id']} | {opt['name']} | Cost={opt['cost']} | EV={opt['ev']:.2f} | WinProb={opt['prob']*100:.0f}%")
        prompt_lines.append(f"\nYour current money: {player.money}\n")
        prompt_lines.append("Choose ONE action.")
        prompt_lines.append("Return ONLY the ID number, or PASS.")
        prompt_lines.append("Do NOT explain.")
        prompt = "\n".join(prompt_lines)

        # opportunist arbitrage lock (forced action selection)
        if player.personality == "opportunist":
            forced_candidates = []
            for action in available:
                # skip pass (handled separately below)
                if action["name"].lower().startswith("跳过") or action["name"].lower() == "pass":
                    continue
                ev = action.get("ev", 0)
                prob = action.get("prob", 0)
                guaranteed = action.get("is_guaranteed", False)
                if ev > 0 and (guaranteed or (prob >= 0.95 and ev >= 5)):
                    forced_candidates.append(action)
            if forced_candidates:
                forced_candidates.sort(
                    key=lambda a: (a.get("is_guaranteed", False), a["ev"]),
                    reverse=True
                )
                chosen = forced_candidates[0]
                self.game_log.append({
                    "round": self.round_num,
                    "player": player.name,
                    "personality": "opportunist",
                    "note": "Arbitrage lock triggered",
                    "action": chosen["name"],
                    "guaranteed": chosen.get("is_guaranteed", False),
                    "expected_gain": chosen.get("ev")
                })
                # print fallback to console for transparency
                if player.name.startswith("DeepSeek"):
                    print(f"[DeepSeek AI决策] 资金:${player.money} | personality:opportunist | 选择: {chosen['id']} (fallback)")
                    print(f"  (fallback原因: Guaranteed arbitrage lock)")
                return chosen["id"]

        # 调用 DeepSeek
        ai_choice = None
        fallback_reason = ""
        if requests is not None and DEEPSEEK_API_KEY != "YOUR_DEEPSEEK_API_KEY_HERE":
            try:
                headers = {
                    "Authorization": f"Bearer {DEEPSEEK_API_KEY}",
                    "Content-Type": "application/json"
                }
                payload = {
                    "model": "deepseek-reasoner",
                    "messages": [
                        {"role": "user", "content": prompt}
                    ],
                    "max_tokens": 10,
                    "temperature": 0.2,
                }
                resp = requests.post(DEEPSEEK_API_URL, json=payload, headers=headers, timeout=10)
                if resp.status_code == 200:
                    data = resp.json()
                    content = ""
                    if "choices" in data and data["choices"]:
                        content = data["choices"][0]["message"]["content"].strip()
                        # 只取第一行
                        content = content.splitlines()[0].strip()
                        # 检查是否 PASS
                        if content.upper() == "PASS":
                            ai_choice = "PASS"
                        else:
                            try:
                                val = int(content)
                                valid_ids = [opt["id"] for opt in available]
                                if val in valid_ids:
                                    ai_choice = val
                                else:
                                    fallback_reason = f"AI返回ID非法({val})"
                            except Exception:
                                fallback_reason = f"AI返回无法解析({content})"
                    else:
                        fallback_reason = "AI响应无choices"
                else:
                    fallback_reason = f"API响应码{resp.status_code}"
            except Exception as e:
                fallback_reason = f"API异常:{e}"
        else:
            fallback_reason = "无API KEY或requests"
        # fallback
        if ai_choice is None:
            # 选择EV最大且player.money足够的spot
            best_ev = float('-inf')
            best_idx = None
            for opt in available:
                if player.money >= self.spots[opt["id"]].cost and opt["ev"] > best_ev:
                    best_ev = opt["ev"]
                    best_idx = opt["id"]
            if best_idx is not None and best_ev > 0:
                ai_choice = best_idx
            else:
                ai_choice = "PASS"
        # 打印AI决策
        if player.name.startswith("DeepSeek"):
            print(f"[DeepSeek AI决策] 资金:${player.money} | 选择: {ai_choice} {'(fallback)' if fallback_reason else ''}")
            if fallback_reason:
                print(f"  (fallback原因: {fallback_reason})")
        return ai_choice

    def calculate_ev_with_guaranteed(self, spot):
        # Returns: ev, prob, reward, is_guaranteed
        prob = 0.0
        potential_reward = spot.reward
        is_guaranteed = False
        # 1. 船位
        if spot.condition_type == 'boat_arrive':
            current_boat = spot.related_boat
            seat_count = 0
            for s in self.spots:
                if (
                    s.condition_type == 'boat_arrive'
                    and s.related_boat == current_boat
                    and s.occupied_by is not None
                ):
                    seat_count += 1
            expected_total_seats = seat_count + 1
            if expected_total_seats > 0:
                potential_reward = current_boat.profit_value / expected_total_seats
            else:
                potential_reward = 0
            prob = self.calculate_probability(current_boat, 14, self.dice_rounds_left)
            is_guaranteed = (current_boat.position > 13)
        # 2. 港口
        elif spot.condition_type == 'port':
            sim_success = 0
            sim_runs = 1000
            req_num = spot.specific_requirement
            arrived_guaranteed = 0
            for b in self.active_boats:
                if b.position > 13:
                    arrived_guaranteed += 1
            if arrived_guaranteed >= req_num:
                is_guaranteed = True
                prob = 1.0
            else:
                is_guaranteed = False
                for _ in range(sim_runs):
                    arrived_count = 0
                    for b in self.active_boats:
                        pos = b.position
                        for _ in range(self.dice_rounds_left):
                            pos += random.randint(1,6)
                        if pos > 13:
                            arrived_count += 1
                    if arrived_count >= req_num:
                        sim_success += 1
                prob = sim_success / sim_runs
        # 3. 修船厂
        elif spot.condition_type == 'shipyard':
            sim_success = 0
            sim_runs = 1000
            req_num = spot.specific_requirement
            wrecked_guaranteed = 0
            for b in self.active_boats:
                if b.position <= 13:
                    wrecked_guaranteed += 1
            if wrecked_guaranteed >= req_num:
                is_guaranteed = True
                prob = 1.0
            else:
                is_guaranteed = False
                for _ in range(sim_runs):
                    wrecked_count = 0
                    for b in self.active_boats:
                        pos = b.position
                        for _ in range(self.dice_rounds_left):
                            pos += random.randint(1,6)
                        if pos <= 13:
                            wrecked_count += 1
                    if wrecked_count >= req_num:
                        sim_success += 1
                prob = sim_success / sim_runs
        # 4. 保险
        elif spot.condition_type == 'insurance':
            sim_runs = 1000
            port_spots = [s for s in self.spots if s.condition_type == 'port' and s.occupied_by is not None]
            if not port_spots:
                prob = 1.0
                potential_reward = 10
            else:
                total_payout = 0.0
                for _ in range(sim_runs):
                    arrived_count = 0
                    for b in self.active_boats:
                        pos = b.position
                        for _ in range(self.dice_rounds_left):
                            pos += random.randint(1,6)
                        if pos > 13:
                            arrived_count += 1
                    payout = 0.0
                    for port_spot in port_spots:
                        req = port_spot.specific_requirement
                        if arrived_count >= req:
                            payout += port_spot.reward
                    total_payout += payout
                avg_payout = total_payout / sim_runs if sim_runs > 0 else 0.0
                prob = 1.0
                potential_reward = 10 - avg_payout
            is_guaranteed = False  # 保险永远不是 guaranteed
        # 5. 海盗
        elif spot.condition_type == 'pirate':
            sim_runs = 1000
            total_pirate_gain = 0.0
            pirate_occurrence = 0
            for _ in range(sim_runs):
                pirate_boats = []
                for b in self.active_boats:
                    pos = b.position
                    for _ in range(self.dice_rounds_left):
                        pos += random.randint(1,6)
                    if pos == 13:
                        pirate_boats.append(b)
                if pirate_boats:
                    pirate_occurrence += 1
                    gain = sum(b.profit_value for b in pirate_boats) * 0.2
                    total_pirate_gain += gain
            prob = pirate_occurrence / sim_runs
            potential_reward = total_pirate_gain / sim_runs if sim_runs > 0 else 0.0
            # guaranteed only if exactly at 13 and pirate slot taken
            is_guaranteed = False
            for b in self.active_boats:
                if b.position == 13:
                    is_guaranteed = True
                    break
        else:
            prob = 0.0
            potential_reward = 0.0
            is_guaranteed = False
        return potential_reward - spot.cost, prob, potential_reward, is_guaranteed

    def elect_governor(self):
        print("\n🏛️ --- 竞选总督阶段 (淘汰拍卖) --- 🏛️")
        print("规则：输入价格竞拍，输入 'p' 永久放弃。最后一人当选。")
        auction_log = []
        highest_bid = 0
        current_winner = None 
        active_bidders = self.players[:] 
        while len(active_bidders) > 1:
            current_player = active_bidders.pop(0)
            if current_player == current_winner:
                active_bidders.insert(0, current_player)
                break
            print(f"\n当前最高出价: ${highest_bid} (由 {current_winner.name if current_winner else '无'} 持有)")
            print(f"轮到 >> {current_player.name} (资金: ${current_player.money})")
            if current_player.is_ai:
                # AI决策
                prompt = self.build_ai_prompt(
                    current_player, "governor_auction",
                    {"highest_bid": highest_bid, "money": current_player.money}
                )
                ai_choice = None
                fallback_reason = ""
                if requests is not None and DEEPSEEK_API_KEY != "YOUR_DEEPSEEK_API_KEY_HERE":
                    try:
                        headers = {
                            "Authorization": f"Bearer {DEEPSEEK_API_KEY}",
                            "Content-Type": "application/json"
                        }
                        payload = {
                            "model": "deepseek-chat",
                            "messages": [
                                {"role": "user", "content": prompt}
                            ],
                            "max_tokens": 10,
                            "temperature": 0.2,
                        }
                        resp = requests.post(DEEPSEEK_API_URL, json=payload, headers=headers, timeout=10)
                        if resp.status_code == 200:
                            data = resp.json()
                            content = ""
                            if "choices" in data and data["choices"]:
                                content = data["choices"][0]["message"]["content"].strip()
                                content = content.splitlines()[0].strip()
                                if content.upper() == "PASS":
                                    ai_choice = "PASS"
                                else:
                                    try:
                                        val = int(content)
                                        if val > highest_bid and val <= current_player.money:
                                            ai_choice = val
                                        else:
                                            fallback_reason = f"AI返回出价非法({val})"
                                    except Exception:
                                        fallback_reason = f"AI返回无法解析({content})"
                        else:
                            fallback_reason = f"API响应码{resp.status_code}"
                    except Exception as e:
                        fallback_reason = f"API异常:{e}"
                else:
                    fallback_reason = "无API KEY或requests"
                # fallback
                if ai_choice is None:
                    # personality fallback
                    p = current_player.personality
                    if p == "risk_averse":
                        ai_choice = "PASS"
                    elif p == "balanced":
                        if current_player.money > highest_bid:
                            ai_choice = highest_bid + 1
                        else:
                            ai_choice = "PASS"
                    elif p == "aggressive":
                        if current_player.money > highest_bid:
                            ai_choice = min(highest_bid + 3, current_player.money)
                        else:
                            ai_choice = "PASS"
                    else:
                        ai_choice = "PASS"
                print(f"[DeepSeek AI决策] 资金:${current_player.money} | personality:{current_player.personality} | 选择: {ai_choice} {'(fallback)' if fallback_reason else ''}")
                if fallback_reason:
                    print(f"  (fallback原因: {fallback_reason})")
                # 处理AI决策
                if ai_choice == "PASS":
                    print(f"👋 {current_player.name} 退出了竞选。")
                    continue
                else:
                    bid = int(ai_choice)
                    highest_bid = bid
                    current_winner = current_player
                    # 记录AI出价到拍卖日志
                    auction_log.append({
                        "round": self.round_num,
                        "event": "governor_bid",
                        "player": current_player.name,
                        "bid": bid
                    })
                    print(f"🔥 {current_player.name} 出价 ${bid} 领先！")
                    active_bidders.append(current_player)
                    continue
            else:
                while True:
                    user_input = input(f"请输入出价 (高于 {highest_bid}) 或 'p' 放弃: ").strip().lower()
                    if user_input == 'p':
                        print(f"👋 {current_player.name} 退出了竞选。")
                        break
                    try:
                        bid = int(user_input)
                        if bid > highest_bid and bid <= current_player.money:
                            highest_bid = bid
                            current_winner = current_player
                            # 记录真人玩家出价到拍卖日志
                            auction_log.append({
                                "round": self.round_num,
                                "event": "governor_bid",
                                "player": current_player.name,
                                "bid": bid
                            })
                            print(f"🔥 {current_player.name} 出价 ${bid} 领先！")
                            active_bidders.append(current_player)
                            break
                        elif bid <= highest_bid:
                            print(f"出价必须高于 ${highest_bid}！")
                        elif bid > current_player.money:
                            print("资金不足！")
                    except ValueError:
                        print("输入无效。")
        winner = active_bidders[0]
        winner.money -= highest_bid
        # 记录最终中标日志
        auction_log.append({
            "round": self.round_num,
            "event": "governor_win",
            "player": winner.name,
            "bid": highest_bid
        })
        print(f"\n🎉 {winner.name} 支付 ${highest_bid} 成为总督！")
        self.governor = winner
        for p in self.players:
            p.is_governor = (p == winner)
        # 合并本轮拍卖日志到总日志
        self.game_log.extend(auction_log)
        # --- 总督购买股票权利 ---
        governor = winner
        affordable = [
            c for c, v in self.market.items()
            if max(v, 5) <= governor.money
        ]
        if affordable:
            choice = random.choice(affordable) if governor.is_ai else affordable[0]
            price = max(self.market[choice], 5)
            current_total = sum(pl.stocks.get(choice, 0) for pl in self.players)
            if current_total >= self.stock_limit[choice]:
                print(f"⚠️ {choice} 股票已达上限（{self.stock_limit[choice]} 张），无法再购买")
            else:
                governor.money -= price
                governor.stocks[choice] = governor.stocks.get(choice, 0) + 1
                self.game_log.append({
                    "round": self.round_num,
                    "event": "buy_stock",
                    "player": governor.name,
                    "commodity": choice,
                    "price": price
                })
                print(f"📈 总督 {governor.name} 购买股票：{choice} ×1 ，花费 ${price}")
                print(f"    当前持有：{governor.stocks[choice]} 张 | 市价 ${self.market[choice]}")

    def choose_goods(self):
        # 由总督选择三种货物，显示编号，输入编号选择且不能重复
        all_goods = list(GOODS_CONFIG.keys())
        chosen_idx = []
        print(f"\n📦 --- 总督选定货物 --- 📦")
        print("可选货物:")
        for idx, good in enumerate(all_goods):
            print(f"  {idx}: {good} (进港收益 ${GOODS_CONFIG[good]})")
        governor = self.governor
        governor_name = governor.name if governor else "总督"
        if governor.is_ai:
            # AI选择
            goods_opts = [(idx, name, GOODS_CONFIG[name]) for idx, name in enumerate(all_goods)]
            prompt = self.build_ai_prompt(governor, "choose_goods", {"goods": goods_opts})
            ai_result = None
            fallback_reason = ""
            if requests is not None and DEEPSEEK_API_KEY != "YOUR_DEEPSEEK_API_KEY_HERE":
                try:
                    headers = {
                        "Authorization": f"Bearer {DEEPSEEK_API_KEY}",
                        "Content-Type": "application/json"
                    }
                    payload = {
                        "model": "deepseek-chat",
                        "messages": [
                            {"role": "user", "content": prompt}
                        ],
                        "max_tokens": 20,
                        "temperature": 0.2,
                    }
                    resp = requests.post(DEEPSEEK_API_URL, json=payload, headers=headers, timeout=10)
                    if resp.status_code == 200:
                        data = resp.json()
                        content = ""
                        if "choices" in data and data["choices"]:
                            content = data["choices"][0]["message"]["content"].strip()
                            content = content.splitlines()[0].strip()
                            # 提取三个数字
                            import re
                            nums = re.findall(r'\d+', content)
                            idxs = [int(x) for x in nums if x.isdigit()]
                            idxs = list(dict.fromkeys(idxs))  # 去重
                            if len(idxs) == 3 and all(0 <= x < len(all_goods) for x in idxs):
                                ai_result = idxs
                            else:
                                fallback_reason = f"AI返回格式非法({content})"
                        else:
                            fallback_reason = "AI响应无choices"
                    else:
                        fallback_reason = f"API响应码{resp.status_code}"
                except Exception as e:
                    fallback_reason = f"API异常:{e}"
            else:
                fallback_reason = "无API KEY或requests"
            # fallback
            if ai_result is None:
                # personality fallback
                p = governor.personality
                values = [GOODS_CONFIG[g] for g in all_goods]
                if p == "balanced":
                    # 选收益最高的三种
                    idxs = sorted(range(len(values)), key=lambda i: -values[i])[:3]
                    ai_result = idxs
                elif p == "risk_averse":
                    # 选中等收益
                    idxs = sorted(range(len(values)), key=lambda i: abs(values[i] - sum(values)/len(values)))[:3]
                    ai_result = idxs
                elif p == "aggressive":
                    # 选最高收益+波动大的
                    # 先选最高，再选剩下最大和最小
                    idxs = sorted(range(len(values)), key=lambda i: -values[i])
                    if len(idxs) >= 3:
                        ai_result = [idxs[0], idxs[1], idxs[-1]]
                    else:
                        ai_result = idxs[:3]
                else:
                    ai_result = [0, 1, 2]
            print(f"[DeepSeek AI决策] personality:{governor.personality} | 选择: {ai_result} {'(fallback)' if fallback_reason else ''}")
            if fallback_reason:
                print(f"  (fallback原因: {fallback_reason})")
            chosen_idx = ai_result
        else:
            for i in range(3):
                while True:
                    try:
                        raw = input(f"{governor_name} 请选择第{i+1}种货物编号: ").strip()
                        idx = int(raw)
                        if idx < 0 or idx >= len(all_goods):
                            print("无效编号，请重新输入。")
                            continue
                        if idx in chosen_idx:
                            print("该货物已被选择，请选择不同的货物。")
                            continue
                        chosen_idx.append(idx)
                        break
                    except ValueError:
                        print("请输入数字编号。")
        self.active_goods = [all_goods[i] for i in chosen_idx]
        print("本轮货物:")
        for g in self.active_goods:
            print(f"  - {g}: 进港收益 ${GOODS_CONFIG[g]}")

    def reset_round(self):
        # 初始化船只
        self.boats = []
        for g_name in self.active_goods:
            self.boats.append(Boat(g_name, GOODS_CONFIG[g_name]))
        
        self.active_boats = self.boats
        self.dice_rounds_left = 3
        self.spots = []

        # --- 生成棋盘位置 ---
        # 1. 生成船位 (玉石船4个位置[3,4,5,6]，其他货物船3个位置[3,4,5])
        for boat in self.active_boats:
            if boat.name == "玉石":
                seat_costs = JADE_BOAT_SEAT_COSTS
            else:
                seat_costs = OTHER_BOAT_SEAT_COSTS
            for i, cost in enumerate(seat_costs):
                spot_name = f"{boat.name}位-{i+1}"
                spot = GameSpot(spot_name, cost, 0, 'boat_arrive', related_boat=boat)
                self.spots.append(spot)

        # 2. 生成港口位置 (Port) 扩展为三个位置
        self.spots.append(GameSpot("港口A (>=1船进)", 4, 6, 'port', specific_requirement=1))
        self.spots.append(GameSpot("港口B (>=2船进)", 3, 8, 'port', specific_requirement=2))
        self.spots.append(GameSpot("港口C (>=3船进)", 2, 15, 'port', specific_requirement=3))

        # 3. 生成修船厂位置 (Shipyard) 扩展为三个位置
        self.spots.append(GameSpot("修船厂A (>=1船毁)", 4, 6, 'shipyard', specific_requirement=1))
        self.spots.append(GameSpot("修船厂B (>=2船毁)", 3, 8, 'shipyard', specific_requirement=2))
        self.spots.append(GameSpot("修船厂C (>=3船毁)", 2, 15, 'shipyard', specific_requirement=3))

        # 4. 保险位置：仅保留一个保险公司位置，且成本为0
        self.spots.append(GameSpot("保险公司", 0, 10, 'insurance'))
        # 5. 海盗位置（收益为所有船未进港时获得全部收益20%）
        self.spots.append(GameSpot("海盗A", 5, 0, 'pirate'))
        self.spots.append(GameSpot("海盗B", 5, 0, 'pirate'))

    def set_initial_boat_positions(self):
        print(f"\n🚢 --- 总督 {self.governor.name} 设置船初始位置 (总和=9) --- 🚢")
        governor = self.governor
        boats = self.active_boats
        if governor.is_ai:
            # AI决策
            boat_opts = [(b.name, 5) for b in boats]
            prompt = self.build_ai_prompt(governor, "set_boat_position", {"boats": boat_opts, "total": 9})
            ai_result = None
            fallback_reason = ""
            if requests is not None and DEEPSEEK_API_KEY != "YOUR_DEEPSEEK_API_KEY_HERE":
                try:
                    headers = {
                        "Authorization": f"Bearer {DEEPSEEK_API_KEY}",
                        "Content-Type": "application/json"
                    }
                    payload = {
                        "model": "deepseek-chat",
                        "messages": [
                            {"role": "user", "content": prompt}
                        ],
                        "max_tokens": 20,
                        "temperature": 0.2,
                    }
                    resp = requests.post(DEEPSEEK_API_URL, json=payload, headers=headers, timeout=10)
                    if resp.status_code == 200:
                        data = resp.json()
                        content = ""
                        if "choices" in data and data["choices"]:
                            content = data["choices"][0]["message"]["content"].strip()
                            content = content.splitlines()[0].strip()
                            import re
                            nums = re.findall(r'\d+', content)
                            vals = [int(x) for x in nums if x.isdigit()]
                            if len(vals) == 3 and sum(vals) == 9 and all(0 <= x <= 5 for x in vals):
                                ai_result = vals
                            else:
                                fallback_reason = f"AI返回格式非法({content})"
                        else:
                            fallback_reason = "AI响应无choices"
                    else:
                        fallback_reason = f"API响应码{resp.status_code}"
                except Exception as e:
                    fallback_reason = f"API异常:{e}"
            else:
                fallback_reason = "无API KEY或requests"
            # fallback
            if ai_result is None:
                # personality fallback
                p = governor.personality
                if p == "balanced":
                    # 平均分
                    base = 9 // 3
                    rem = 9 - base * 3
                    vals = [base] * 3
                    for i in range(rem):
                        vals[i] += 1
                    ai_result = vals
                elif p == "aggressive":
                    # 集中押高价值船
                    # 价值降序
                    sorted_idx = sorted(range(3), key=lambda i: boats[i].profit_value, reverse=True)
                    vals = [0, 0, 0]
                    vals[sorted_idx[0]] = 5
                    vals[sorted_idx[1]] = 4
                    vals[sorted_idx[2]] = 0
                    ai_result = vals
                elif p == "risk_averse":
                    # 分散
                    ai_result = [3, 3, 3]
                else:
                    ai_result = [3, 3, 3]
            print(f"[DeepSeek AI决策] personality:{governor.personality} | 选择: {ai_result} {'(fallback)' if fallback_reason else ''}")
            if fallback_reason:
                print(f"  (fallback原因: {fallback_reason})")
            for i, boat in enumerate(boats):
                boat.position = ai_result[i]
        else:
            remaining = 9
            for boat in boats:
                if remaining <= 0:
                    boat.position = 0
                    continue
                while True:
                    try:
                        prompt = f"{boat.name} (当前0, 剩余点数{remaining}): "
                        val = int(input(prompt))
                        if 0 <= val <= 5 and val <= remaining:
                            boat.position = val
                            remaining -= val
                            break
                        else:
                            print("无效数值 (0-5 且不超过剩余点数)")
                    except ValueError:
                        print("请输入数字")

    def calculate_probability(self, boat, target_pos, rolls_left, simulations=1500):
        # 进港: 必须大于13才算进港
        if boat.has_arrived: return 1.0 if target_pos > 13 else 0.0
        if boat.position > 13: return 1.0

        success = 0
        for _ in range(simulations):
            pos = boat.position
            for _ in range(rolls_left):
                pos += random.randint(1, 6)
            if target_pos > 13:
                if pos > 13:
                    success += 1
            else:
                if pos == 13:
                    success += 1
        return success / simulations

    def calculate_ev(self, spot):
        prob = 0.0
        potential_reward = spot.reward

        # 1. 船位计算，考虑已选座位数，平分收益
        if spot.condition_type == 'boat_arrive':
            current_boat = spot.related_boat
            seat_count = 0
            for s in self.spots:
                if (
                    s.condition_type == 'boat_arrive'
                    and s.related_boat == current_boat
                    and s.occupied_by is not None
                ):
                    seat_count += 1
            expected_total_seats = seat_count + 1
            if expected_total_seats > 0:
                potential_reward = current_boat.profit_value / expected_total_seats
            else:
                potential_reward = 0
            prob = self.calculate_probability(current_boat, 14, self.dice_rounds_left)

        # 2. 港口计算 (N艘船进港的概率)
        elif spot.condition_type == 'port':
            sim_success = 0
            sim_runs = 1000
            req_num = spot.specific_requirement
            for _ in range(sim_runs):
                arrived_count = 0
                for b in self.active_boats:
                    pos = b.position
                    for _ in range(self.dice_rounds_left):
                        pos += random.randint(1,6)
                    if pos > 13:
                        arrived_count += 1
                if arrived_count >= req_num:
                    sim_success += 1
            prob = sim_success / sim_runs

        # 3. 修船厂计算 (N艘船没进港的概率)
        elif spot.condition_type == 'shipyard':
            sim_success = 0
            sim_runs = 1000
            req_num = spot.specific_requirement
            for _ in range(sim_runs):
                wrecked_count = 0
                for b in self.active_boats:
                    pos = b.position
                    for _ in range(self.dice_rounds_left):
                        pos += random.randint(1,6)
                    if pos <= 13:
                        wrecked_count += 1
                if wrecked_count >= req_num:
                    sim_success += 1
            prob = sim_success / sim_runs

        # 4. 保险位置：修正为只计算已被玩家选择的港口格子的赔付期望
        elif spot.condition_type == 'insurance':
            sim_runs = 1000
            port_spots = [s for s in self.spots if s.condition_type == 'port' and s.occupied_by is not None]
            if not port_spots:
                # 没有玩家选择港口，保险预期收益就是10
                prob = 1.0
                potential_reward = 10
            else:
                # 只计算已被玩家选择的港口格子的赔付
                total_payout = 0.0
                for _ in range(sim_runs):
                    arrived_count = 0
                    for b in self.active_boats:
                        pos = b.position
                        for _ in range(self.dice_rounds_left):
                            pos += random.randint(1,6)
                        if pos > 13:
                            arrived_count += 1
                    payout = 0.0
                    for port_spot in port_spots:
                        req = port_spot.specific_requirement
                        if arrived_count >= req:
                            payout += port_spot.reward
                    total_payout += payout
                avg_payout = total_payout / sim_runs if sim_runs > 0 else 0.0
                prob = 1.0
                potential_reward = 10 - avg_payout

        # 5. 海盗位置：只在三轮骰子结束后，船恰好停在13格时才有收益
        elif spot.condition_type == 'pirate':
            sim_runs = 1000
            total_pirate_gain = 0.0
            pirate_occurrence = 0
            for _ in range(sim_runs):
                pirate_boats = []
                for b in self.active_boats:
                    pos = b.position
                    for _ in range(self.dice_rounds_left):
                        pos += random.randint(1,6)
                    if pos == 13:
                        pirate_boats.append(b)
                if pirate_boats:
                    gain = sum(b.profit_value for b in pirate_boats)
                    total_pirate_gain += gain
                    pirate_occurrence += 1
            # 概率为出现至少一艘被海盗掠夺的次数/总模拟次数
            prob = pirate_occurrence / sim_runs if sim_runs > 0 else 0.0
            potential_reward = (total_pirate_gain / sim_runs) if sim_runs > 0 else 0.0
        ev = (prob * potential_reward) - spot.cost
        return ev, prob, potential_reward

    def print_status(self):
        print("\n" + "-"*60)
        print(f"回合: {self.round_num} | 剩余掷骰: {self.dice_rounds_left}")
        print(f"{'船名 (价值)':<15} | {'位置':<5} | {'距港口':<6} | {'进港率':<8}")
        for b in self.active_boats:
            dist = 13 - b.position
            # 修正进港率计算：必须大于13格才能进港，考虑剩余骰子轮数
            prob = self.calculate_probability(b, 14, self.dice_rounds_left)
            name_val = f"{b.name} (${b.profit_value})"
            print(f"{name_val:<15} | {b.position:<5} | {dist:<6} | {prob*100:.0f}%")
        print("-" * 60)
        print("\n📈 股票市场：")
        for c, v in self.market.items():
            print(f"  {c}: ${v}", end=" | ")
        print("\n")
        print("👤 玩家股票持仓：")
        for p in self.players:
            stocks = ", ".join([f"{k}×{v}" for k, v in p.stocks.items()])
            print(f"  {p.name}: {stocks if stocks else '无'}")

    def play_worker_placement_round(self):
        # 总督玩家先选择位置，然后按玩家顺序依次轮流选择（例如三号总督，先选择完，再轮到四号，然后依次循环）
        gov_idx = None
        for idx, p in enumerate(self.players):
            if p.is_governor:
                gov_idx = idx
                break
        if gov_idx is None:
            gov_idx = 0
        # 按总督为起点的顺序循环
        ordered_players = []
        num_players = len(self.players)
        for i in range(num_players):
            ordered_players.append(self.players[(gov_idx + i) % num_players])
        for pi, player in enumerate(ordered_players):
            self.print_status()
            print(f"🛑 轮到 {player.name} (资金: ${player.money})")
            if self.show_ev:
                print(f"{'ID':<3}| {'位置':<14} | {'成本':<4} | {'收益':<4} | {'胜率':<5} | {'EV (期望)'}")
                print("-" * 65)
            else:
                print(f"{'ID':<3}| {'位置':<14} | {'成本':<4} | {'类型'}")
                print("-" * 40)
            idx = 0
            valid_choices = []
            spot_data = []
            for spot in self.spots:
                if spot.occupied_by is None:
                    ev, prob, pot_reward = self.calculate_ev(spot)
                    if self.show_ev:
                        ev_str = f"{ev:.1f}"
                        if ev > 2.0: ev_str = f"🔥{ev_str}"
                        elif ev > 0: ev_str = f" {ev_str}"
                        else: ev_str = f" {ev_str}"
                        row = f"{idx:<3}| {spot.name:<14} | {spot.cost:<4} | {pot_reward:<4} | {prob*100:.0f}%  | {ev_str}"
                        print(row)
                    else:
                        type_map = {
                            'boat_arrive': '船',
                            'port': '港口',
                            'shipyard': '修船厂',
                            'insurance': '保险',
                            'pirate': '海盗'
                        }
                        type_str = type_map.get(spot.condition_type, spot.condition_type)
                        row = f"{idx:<3}| {spot.name:<14} | {spot.cost:<4} | {type_str}"
                        print(row)
                    valid_choices.append(idx)
                    spot_data.append((idx, spot.name, spot.cost, ev, prob))
                else:
                    print(f"{idx:<3}| {spot.name:<14} | [已由 {spot.occupied_by.name} 占据]")
                idx += 1
            # AI 玩家统一决策入口
            if player.is_ai:
                choice_action = self.ai_choose_action(player)
                if choice_action is None:
                    print(f"{player.name} 没有可用位置，自动跳过。")
                    player.forfeit_round_profit = True
                    self.game_log.append({
                        "round": self.round_num,
                        "player": player.name,
                        "action": "NO_AVAILABLE_SPOT",
                        "note": "No available spot, profit forfeited"
                    })
                    time.sleep(0.5)
                    continue
                ai_choice = choice_action["id"]
                spot = self.spots[ai_choice]
                if spot.occupied_by is not None:
                    print("AI选中位置已被占用，跳过。")
                    continue
                if player.money < spot.cost:
                    print("AI资金不足，跳过。")
                    continue
                # 记录 money_before
                money_before = player.money
                ev = choice_action.get("expected_gain", 0)
                prob = choice_action.get("success_probability", 0)
                player.money -= spot.cost
                spot.occupied_by = player
                print(f"✅ {player.name} 成功下注 {spot.name}")
                if spot.condition_type == 'insurance':
                    player.money += 10
                    player.insurance_spots.append(spot)
                log_entry = {
                    "round": self.round_num,
                    "player": player.name,
                    "personality": player.personality,
                    "spot_id": ai_choice,
                    "spot_name": spot.name,
                    "spot_type": spot.condition_type,
                    "cost": spot.cost,
                    "expected_value": ev,
                    "success_probability": prob,
                    "money_before": money_before,
                    "money_after": player.money,
                }
                self.game_log.append(log_entry)
                time.sleep(0.5)
                continue
            else:
                # 人类玩家输入循环
                while True:
                    try:
                        choice = int(input(f"{player.name}, 选择 ID: "))
                        if choice not in valid_choices:
                            print("无效ID")
                            continue
                        spot = self.spots[choice]
                        if spot.occupied_by is not None:
                            print("位置已被占用！")
                            continue
                        if player.money < spot.cost:
                            print("资金不足！")
                            continue
                        # 记录 money_before
                        money_before = player.money
                        # 记录EV和概率
                        ev, prob, _pot_reward = self.calculate_ev(spot)
                        # 成功放置
                        player.money -= spot.cost
                        spot.occupied_by = player
                        print(f"✅ 成功下注 {spot.name}")
                        # 保险功能：放置保险格立即+10资金，记录保险位置
                        if spot.condition_type == 'insurance':
                            player.money += 10
                            player.insurance_spots.append(spot)
                        # 日志记录
                        log_entry = {
                            "round": self.round_num,
                            "player": player.name,
                            "personality": player.personality,
                            "spot_id": choice,
                            "spot_name": spot.name,
                            "spot_type": spot.condition_type,
                            "cost": spot.cost,
                            "expected_value": ev,
                            "success_probability": prob,
                            "money_before": money_before,
                            "money_after": player.money,
                        }
                        self.game_log.append(log_entry)
                        break
                    except ValueError:
                        print("请输入数字")
                time.sleep(0.5)

    def roll_dice_phase(self):
        print("\n🎲 --- 掷骰子移动 --- 🎲")
        time.sleep(1)
        for boat in self.active_boats:
            roll = random.randint(1, 6)
            boat.move(roll)
            print(f"🌊 {boat.name} 前进 {roll} 格 -> 目前在 {boat.position}")
        self.dice_rounds_left -= 1
        input(">> 按回车继续...")

    def resolve_payouts(self):
        print("\n💰 --- 本轮结算 --- 💰")
        # 判定结果
        arrived_boats = [b for b in self.active_boats if b.position > 13]
        pirate_boats = [b for b in self.active_boats if b.position == 13]
        wrecked_boats = [b for b in self.active_boats if b.position <= 13]
        arrived_count = len(arrived_boats)
        wrecked_count = len(wrecked_boats)

        print(f"进港船只: {', '.join([b.name for b in arrived_boats]) if arrived_boats else '无'}")
        if pirate_boats:
            print(f"被海盗掠夺船只: {', '.join([b.name for b in pirate_boats])}")

        # 船只收益分配映射：船 -> [玩家列表]
        boat_spot_players = {}
        for spot in self.spots:
            if spot.condition_type == 'boat_arrive' and spot.occupied_by:
                boat = spot.related_boat
                if boat not in boat_spot_players:
                    boat_spot_players[boat] = []
                boat_spot_players[boat].append(spot.occupied_by)

        # 统计海盗玩家列表
        pirate_players = [
            spot.occupied_by
            for spot in self.spots
            if spot.condition_type == 'pirate' and spot.occupied_by is not None
        ]

        # 保险格/海盗格/普通格结算
        for spot in self.spots:
            if spot.occupied_by:
                player = spot.occupied_by
                win = False
                reward = 0
                source_name = None
                # 1. 船位结算
                if spot.condition_type == 'boat_arrive':
                    if spot.related_boat in arrived_boats:
                        win = True
                        # 平均分配船只收益
                        players_on_boat = boat_spot_players.get(spot.related_boat, [])
                        if players_on_boat:
                            reward = spot.related_boat.profit_value / len(players_on_boat)
                        else:
                            reward = 0
                        source_name = spot.related_boat.name + " Ship"
                # 2. 港口结算
                elif spot.condition_type == 'port':
                    if arrived_count >= spot.specific_requirement:
                        win = True
                        reward = spot.reward
                        source_name = spot.name
                # 3. 修船厂结算
                elif spot.condition_type == 'shipyard':
                    if wrecked_count >= spot.specific_requirement:
                        win = True
                        reward = spot.reward
                        source_name = spot.name
                # 4. 保险格：直接获得+10，无需判定
                elif spot.condition_type == 'insurance':
                    win = True
                    reward = 10
                    source_name = "Insurance"
                # 5. 海盗格：获得所有正好=13的船收益（全部货物价值），多名海盗平分
                elif spot.condition_type == 'pirate':
                    if pirate_boats and pirate_players:
                        win = True
                        total_loot = sum(b.profit_value for b in pirate_boats)
                        reward = total_loot / len(pirate_players)
                        source_name = "Pirate (shared)"
                if win:
                    if not player.forfeit_round_profit:
                        print(f"🏆 {player.name} ({spot.name}) 获利 +${reward:.1f}")
                        player.money += reward
                        # 日志记录
                        self.game_log.append({
                            "round": self.round_num,
                            "player": player.name,
                            "event": "settlement",
                            "source": source_name if source_name else spot.name,
                            "actual_reward": reward,
                            "money_after": player.money
                        })
                    else:
                        print(f"⏩ {player.name} ({spot.name}) 本轮PASS，收益作废")
                        self.game_log.append({
                            "round": self.round_num,
                            "player": player.name,
                            "event": "settlement_skipped_due_to_PASS",
                            "source": source_name if source_name else spot.name,
                            "note": "Profit forfeited due to PASS"
                        })
                else:
                    print(f"❌ {player.name} ({spot.name}) 投资失败")

        # 统计本轮进港的货物
        for b in arrived_boats:
            self.goods_arrival_count[b.name] += 1
            # --- 股票价格上升 ---
            # 将中文货物名映射到英文股票名
            commodity_map = {
                "玉石": "Jade",
                "红绸缎": "Silk",
                "人参": "Ginseng",
                "肉豆蔻": "Nutmeg"
            }
            commodity = commodity_map.get(b.name, None)
            if commodity is not None:
                current = self.market[commodity]
                steps = self.market_steps
                if current in steps:
                    idx = steps.index(current)
                    if idx < len(steps) - 1:
                        self.market[commodity] = steps[idx + 1]
                else:
                    # 容错：若数值异常，直接推到最近不小于当前值的阶梯
                    for v in steps:
                        if v > current:
                            self.market[commodity] = v
                            break
                self.game_log.append({
                    "round": self.round_num,
                    "event": "market_increase",
                    "commodity": commodity,
                    "new_value": self.market[commodity]
                })

    def check_game_end(self):
        # 仅由股票市场终止条件决定游戏结束
        if any(v >= self.market_end_value for v in self.market.values()):
            return True
        return False

    def export_game_log(self):
        import csv
        import datetime
        if not self.game_log:
            return
        # Gather all possible keys for header (union of all dict keys)
        keys = set()
        for entry in self.game_log:
            keys.update(entry.keys())
        fieldnames = list(keys)
        # Order by typical analysis columns if present
        preferred_order = [
            "round", "player", "personality", "spot_id", "spot_name", "spot_type", "cost",
            "expected_value", "success_probability", "money_before", "money_after",
            "event", "source", "actual_reward"
        ]
        # Sort fieldnames: preferred first, rest after
        fieldnames = [k for k in preferred_order if k in fieldnames] + [k for k in fieldnames if k not in preferred_order]
        timestamp = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")
        import os
        base_dir = os.path.expanduser("~/Desktop/mania/game_log")
        os.makedirs(base_dir, exist_ok=True)
        filename = os.path.join(base_dir, f"manila_game_log_{timestamp}.csv")
        with open(filename, "w", newline="", encoding="utf-8") as f:
            writer = csv.DictWriter(f, fieldnames=fieldnames)
            writer.writeheader()
            writer.writerows(self.game_log)
        print(f"📁 本局游戏日志已保存为：{filename}")

    def run(self):
        # safety guard: ensure market exists
        if not hasattr(self, "market"):
            raise RuntimeError("Market not initialized before run()")
        print("=== 马尼拉 (Manila) 模拟器 v2.0 ===")
        # --- 开局发放股票 ---
        import random
        commodities = list(self.market.keys())
        for p in self.players:
            for _ in range(2):
                available = [x for x in commodities if sum(pl.stocks.get(x, 0) for pl in self.players) < self.stock_limit[x]]
                if not available:
                    continue
                c = random.choice(available)
                p.stocks[c] = p.stocks.get(c, 0) + 1
                self.game_log.append({
                    "round": 0,
                    "event": "initial_stock",
                    "player": p.name,
                    "commodity": c,
                    "count": 1
                })
        print("\n📊 初始股票分配：")
        for p in self.players:
            stock_str = ", ".join([f"{k}×{v}" for k, v in p.stocks.items()])
            print(f"{p.name}: {stock_str if stock_str else '无'}")
        print("-" * 40)
        while True:
            self.elect_governor()
            self.choose_goods()
            self.reset_round()
            self.set_initial_boat_positions()

            # 三次放置/掷骰流程
            while self.dice_rounds_left > 0:
                self.play_worker_placement_round()
                self.roll_dice_phase()

            self.resolve_payouts()

            # 判断游戏是否结束
            if self.check_game_end():
                print("\n=== 游戏结束条件触发 ===")
                # 股票市场终止条件显示
                for c, v in self.market.items():
                    if v >= self.market_end_value:
                        print(f"📈 股票价格达到 30，游戏结束")
                        print(f"股票【{c}】市值已达 {v}，游戏结束！")
                print("\n最终资金:")
                # 终局结算：股票价值计入资产
                for p in self.players:
                    stock_value = 0
                    for c, cnt in p.stocks.items():
                        stock_value += cnt * self.market[c]
                    p.money += stock_value
                    self.game_log.append({
                        "round": self.round_num,
                        "event": "final_stock_value",
                        "player": p.name,
                        "value": stock_value
                    })
                for p in self.players:
                    print(f"{p.name}: ${p.money}")
                # 追加最终资金统计日志
                for p in self.players:
                    self.game_log.append({
                        "round": self.round_num,
                        "event": "final_money",
                        "player": p.name,
                        "money_final": p.money
                    })
                # 导出日志
                self.export_game_log()
                print("📊 游戏数据已导出：manila_game_log.csv")
                break
            else:
                self.round_num += 1
                # 清空每个玩家的保险位置和海盗收益
                for p in self.players:
                    p.insurance_spots = []
                    p.pirate_loot = 0
                    # 回合结束时重置PASS收益丧失状态
                    p.forfeit_round_profit = False
                print(f"\n--- 进入第 {self.round_num} 回合 ---")

if __name__ == "__main__":
    game = ManilaGame()
    game.run()