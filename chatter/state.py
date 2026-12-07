"""模块级共享状态（在 create_app/register_into 时初始化）。"""
import logging
import os

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DATA_DIR = PROJECT_ROOT
TEMPLATE_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'templates')
STATIC_DIR = os.path.join(PROJECT_ROOT, 'static')

logger = logging.getLogger('syh-chatter')

usernames, passwords, user_colors, admins = [], [], [], []
settings, server_ip, base_path = {}, '', ''
loginings = []
client = db = database = mutes = traffic = groups = app = None


def read_lines(filename):
    try:
        with open(os.path.join(DATA_DIR, filename), 'r', encoding='utf-8') as f:
            return [line.strip() for line in f.read().splitlines()]
    except FileNotFoundError:
        return []


def setup_logger():
    if not logger.handlers:
        h = logging.FileHandler(os.path.join(DATA_DIR, 'log.txt'), encoding='utf-8')
        h.setFormatter(logging.Formatter('%(asctime)s - %(levelname)s - %(message)s'))
        logger.addHandler(h)
    logger.setLevel(logging.INFO)
