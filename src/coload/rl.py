"""Reinforcement-learning sandbox for contention-aware yard block allocation (docs/05).

A deliberately small environment: container 'lots' of SF groups arrive one by one
and must be assigned to a yard block. The cost of an assignment is the incremental
pairwise contention it creates (using the W matrix produced by scoring.py) plus
travel distance to the group's berth. Capacity is finite, so a myopic greedy policy
can paint itself into a corner: that is where RL has room to help.

Replace this with a proper TC1 digital twin (RTG dynamics, berth plan, real load
sequences) before trusting any policy.
"""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np


@dataclass
class YardEnvConfig:
    n_blocks: int = 12
    lots_per_block: int = 10          # 1 lot ~ 20 containers
    episode_lots: int = 100
    w_contention: float = 1.0
    w_travel: float = 0.6
    seed: int = 0


class YardAllocationEnv:
    def __init__(self, W: np.ndarray, group_probs: np.ndarray, group_berth_x: np.ndarray,
                 block_x: np.ndarray, cfg: YardEnvConfig):
        self.W = np.asarray(W, float)
        self.p = np.asarray(group_probs, float) / np.sum(group_probs)
        self.gx = np.asarray(group_berth_x, float)
        self.bx = np.asarray(block_x, float)
        self.cfg = cfg
        self.G = len(self.p)
        self.B = cfg.n_blocks
        self.rng = np.random.default_rng(cfg.seed)
        self.dist = np.abs(self.bx[None, :] - self.gx[:, None]) / 800.0      # (G, B) in quay lengths

    def reset(self, seed: int | None = None):
        rng = np.random.default_rng(seed) if seed is not None else self.rng
        self.arrivals = rng.choice(self.G, size=self.cfg.episode_lots, p=self.p)
        self.n = np.zeros((self.B, self.G))
        self.t = 0
        return self._obs()

    def _obs(self):
        return {"g": int(self.arrivals[self.t]), "n": self.n.copy(), "t": self.t}

    def mask(self):
        return self.n.sum(1) < self.cfg.lots_per_block

    def action_costs(self, g: int) -> tuple[np.ndarray, np.ndarray]:
        dcont = self.n @ self.W[g]                 # incremental sum_{g'} W[g,g'] n[b,g']
        return dcont, self.dist[g]

    def step(self, a: int):
        g = int(self.arrivals[self.t])
        dcont, dist = self.action_costs(g)
        cost = self.cfg.w_contention * dcont[a] + self.cfg.w_travel * dist[a]
        self.n[a, g] += 1
        self.t += 1
        done = self.t >= self.cfg.episode_lots
        return (None if done else self._obs()), -float(cost), done


# ---------------------------------------------------------------- policies
def features(env: YardAllocationEnv, g: int) -> np.ndarray:
    """Per-action feature matrix phi(s, a), shape (B, F)."""
    dcont, dist = env.action_costs(g)
    fill = env.n.sum(1) / env.cfg.lots_per_block
    remaining = 1 - env.t / env.cfg.episode_lots
    same = env.n[:, g] / env.cfg.lots_per_block
    # how 'dangerous' this block is for the groups still to come (expected future contention)
    future = (env.n @ env.W @ env.p) * remaining
    return np.column_stack([dcont, dist, fill, fill * remaining, same, future])


def policy_random(env, obs, rng):
    m = env.mask()
    return int(rng.choice(np.flatnonzero(m)))


def policy_nearest(env, obs, rng):
    """What a contention-blind planner does: closest block to the berth with space."""
    _, dist = env.action_costs(obs["g"])
    return int(np.argmin(np.where(env.mask(), dist, np.inf)))


def policy_greedy(env, obs, rng):
    dcont, dist = env.action_costs(obs["g"])
    c = env.cfg.w_contention * dcont + env.cfg.w_travel * dist
    return int(np.argmin(np.where(env.mask(), c, np.inf)))


class SoftmaxPolicy:
    """Linear-softmax policy over blocks trained with REINFORCE + baseline."""

    def __init__(self, n_features: int, lr: float = 0.02, seed: int = 0):
        self.theta = np.zeros(n_features)
        self.theta[0], self.theta[1] = -1.0, -0.6          # start from the greedy preference
        self.lr = lr
        self.rng = np.random.default_rng(seed)
        self.baseline = None
        self.mu = None
        self.sd = None

    def probs(self, phi, mask):
        z = (phi - self.mu) / self.sd if self.mu is not None else phi
        logits = z @ self.theta
        logits = np.where(mask, logits, -np.inf)
        logits -= logits[mask].max()
        e = np.exp(logits)
        return e / e.sum(), z

    def act(self, env, obs, rng=None, greedy=False):
        phi = features(env, obs["g"])
        pr, _ = self.probs(phi, env.mask())
        return int(np.argmax(pr)) if greedy else int((rng or self.rng).choice(len(pr), p=pr))

    def fit_scaler(self, env, n_episodes=20):
        rows = []
        for ep in range(n_episodes):
            obs = env.reset(seed=10_000 + ep)
            done = False
            while not done:
                rows.append(features(env, obs["g"]))
                obs, _, done = env.step(policy_greedy(env, obs, None))
        X = np.vstack(rows)
        self.mu, self.sd = X.mean(0), X.std(0) + 1e-6

    def train(self, env, n_episodes=400, seed=0):
        rng = np.random.default_rng(seed)
        history = []
        for ep in range(n_episodes):
            obs = env.reset(seed=ep)
            grads, rewards = [], []
            done = False
            while not done:
                phi = features(env, obs["g"])
                pr, z = self.probs(phi, env.mask())
                a = int(rng.choice(len(pr), p=pr))
                grads.append(z[a] - pr @ z)                 # grad log pi(a|s) for linear softmax
                obs, r, done = env.step(a)
                rewards.append(r)
            G = np.cumsum(rewards[::-1])[::-1]              # reward-to-go
            ret = G[0]
            self.baseline = ret if self.baseline is None else 0.95 * self.baseline + 0.05 * ret
            adv = G - G.mean()                              # per-step centring reduces variance
            g = np.mean([gr * ad for gr, ad in zip(grads, adv)], axis=0)
            self.theta += self.lr * g / (np.abs(adv).mean() + 1e-6)
            history.append(ret)
        return np.array(history)


def evaluate(env, policy_fn, n_episodes=100, seed0=50_000):
    rng = np.random.default_rng(seed0)
    out = []
    for ep in range(n_episodes):
        obs = env.reset(seed=seed0 + ep)
        total, done = 0.0, False
        while not done:
            obs_a = obs
            obs, r, done = env.step(policy_fn(env, obs_a, rng))
            total += r
        out.append(-total)
    return np.array(out)
