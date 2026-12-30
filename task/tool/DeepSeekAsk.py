"""DeepSeek / OpenAI 兼容接口答题模块（移植自上游 V6.0.5）

接口地址与模型名从 task/tool/account_info.json 的 API_BASE / API_MODEL 读取，
未填写时回落到 DeepSeek 官方 + deepseek-chat。
"""
import re

from task.tool import color
from task.tool.api_settings import (
    DEFAULT_MODEL, chat_completion, friendly_error, load_ai_settings,
)


def _build_prompt(_type):
    if _type in ['单选题', '判断题']:
        prompt = ('不要其他话语，我仅需要这些题目的选择答案，返回的答案必须是列表格式，列表中的每个元素都是字符串,'
                  '答案必须从给你的选项中选择，并且只能是其中一个答案，不能自己编造答案,'
                  '最终你给出的答案格式应当类似于下面这样：["答案"]\n')
    elif _type == '多选题':
        prompt = ('不要其他话语，我仅仅需要这些题目的选择答案哟，返回的答案必须是列表格式，列表中的每个元素都是字符串,'
                  '答案必须从给你的选项中选择，可以选择多个答案，不能自己编造答案,'
                  '最终你给出的答案格式应当类似于下面这样：["答案1","答案2",...]\n')
    elif _type in ['简答题', '论述题']:
        prompt = ('不要其他话语，我仅仅需要这些题目的选择答案哟，返回的答案必须是列表格式，列表中的每个元素都是字符串,'
                  '只需给出文字答案即可,不要有多余的内容,答案要都在列表内，不要在列表后再加什么内容,'
                  '最终你给出的答案格式应当类似于下面这样：["答案"]\n')
    elif _type == '填空题':
        prompt = ('不要其他话语，我仅仅需要这些题目的选择答案哟，返回的答案必须是列表格式，列表中的每个元素都是字符串,'
                  '只需给出文字答案即可,不要有多余的内容,答案要都在列表内，不要在列表后再加什么内容,有多少个空，列表中就要有多少个元素,'
                  '最终你给出的答案格式应当类似于下面这样：["答案"]或["答案1","答案2",...]\n')
    else:
        prompt = '''请根据以下题目要求回答问题：
                                                  1.不要其他话语，我仅仅需要这些题目的选择答案哟

                            2.所有题目的答案必须从选项 A、B、C、D 中选择。多选题必须选多个答案，其答案紧挨着即可不用用'/'隔开

                            3.对于判断题，答案只能是 A 或 B，分别对应题目中的 A（对） 和 B（错）。

                            4.简答题只需给出文字答案即可,不要有多余的内容,论述题同样，论述题的答案字数在五十字左右,不要出现字母或题号数字

                            5.填空题的每个答案用“,”隔开

                            6.如果题目重复出现，只需回答一次，不要重复回答。

                            7.请严格按照题目编号顺序给出答案,1,2,3,4这样的题目序号顺序给出选择的答案。
                            每个题目的答案用“/”隔开,答案中不要题号，只需要答案，不用重复问题,不要给多了答案，有多少道题就给多少答案，
                            /的数量是能保持比题目数量少一个，不能多也不能少,不要有换行符

                            8.最终你给出的答案格式应当类似于下面这样：A/B,C,D/C/论述题答案/D/填空题答案1,填空题答案2,...

                            9.请你注意每道题目开头的【】里面内容判断这道题目是什么类型的题目
                                                    \n'''
    return prompt


def _chat(api_key, prompt, model, base_url):
    """单次对话请求，异常向上抛出由调用方翻译"""
    return chat_completion(api_key, prompt, model=model, base_url=base_url,
                           temperature=0.3, timeout=60)


def _pause_log(msg):
    print(color.yellow(msg), flush=True)


def DeepSeekAsk(API_KEY, title, _type):
    """调用 AI 完成答题。兼容 DeepSeek 官方与任意 OpenAI 兼容中转/聚合平台。

    刷课被暂停时，会在发起请求前阻塞等待恢复，避免暂停期间继续消耗 Token。
    """
    from core.pause_control import wait_if_paused

    api_key = (API_KEY or '').strip()
    if not api_key or api_key == 'sk-open_deepseek':
        print(color.red('未配置有效的 API Key，无法使用 AI 答题'), flush=True)
        return '[]'

    wait_if_paused(log=_pause_log)
    prompt = _build_prompt(_type) + title
    settings = load_ai_settings()
    base_url, model = settings['base_url'], settings['model']
    print(color.green(f'AI接口：{base_url} ｜ 模型：{model}'), flush=True)

    try:
        answer = _chat(api_key, prompt, model, base_url)
    except Exception as exc:  # noqa: BLE001
        hint = friendly_error(exc)
        print(color.red(hint), flush=True)
        if model != DEFAULT_MODEL and ('400' in hint or '404' in hint):
            print(color.yellow(f'改用默认模型 {DEFAULT_MODEL} 重试…'), flush=True)
            wait_if_paused(log=_pause_log)
            try:
                answer = _chat(api_key, prompt, DEFAULT_MODEL, base_url)
            except Exception as exc2:  # noqa: BLE001
                print(color.red(friendly_error(exc2)), flush=True)
                return '[]'
        else:
            return '[]'

    # 请求期间若被暂停，先等待恢复，避免暂停状态下继续落盘/作答
    wait_if_paused(log=_pause_log)
    if not answer:
        print(color.red('AI 未返回内容'), flush=True)
        return '[]'
    match = re.search(r'\[(.*?)\]', answer, re.S)
    if match:
        answer = match.group(0)
    print(answer, flush=True)
    return answer
