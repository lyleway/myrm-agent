"""English fixture vocabulary: eight domains of eight pages each."""

from __future__ import annotations

from .corpus_types import Domain, LanguagePack

EN = LanguagePack(
    modifiers=("edge", "internal", "primary", "backup", "legacy", "shared", "private", "encrypted"),
    domains=(
        Domain(
            descriptor="traffic routing between zones",
            heads=("router", "gateway", "firewall", "proxy", "switch", "balancer", "resolver", "bridge"),
            unseen_head="repeater",
            properties=(
                ("timeout", "30 seconds"),
                ("retry limit", "5 attempts"),
                ("connection capacity", "800 sessions"),
                ("bandwidth cap", "200 megabits"),
            ),
            actions=("forwards packets between zones", "records each connection attempt"),
            conditions=("latency rises above the agreed budget", "a link is added to the mesh"),
        ),
        Domain(
            descriptor="durable data persistence",
            heads=("volume", "snapshot", "bucket", "archive", "journal", "replica", "shard", "cache"),
            unseen_head="tape",
            properties=(
                ("retention period", "90 days"),
                ("replication factor", "3 copies"),
                ("block size", "64 kilobytes"),
                ("quota", "500 gigabytes"),
            ),
            actions=("writes blocks to disk", "keeps checksums for every block"),
            conditions=("free space drops below the safety margin", "a disk is replaced"),
        ),
        Domain(
            descriptor="invoicing and payments",
            heads=("invoice", "ledger", "refund", "coupon", "subscription", "tariff", "receipt", "voucher"),
            unseen_head="chargeback",
            properties=(
                ("grace period", "14 days"),
                ("rounding rule", "half up to two decimals"),
                ("payment window", "30 days"),
                ("late fee", "2 percent"),
            ),
            actions=("creates a charge for every order", "keeps an audit trail of amounts"),
            conditions=("a tax rule is amended", "a customer disputes a charge"),
        ),
        Domain(
            descriptor="sign-in and access control",
            heads=("token", "cookie", "credential", "keycard", "directory", "policy", "certificate", "keystore"),
            unseen_head="biometric",
            properties=(
                ("lifetime", "8 hours"),
                ("rotation interval", "30 days"),
                ("failure limit", "10 attempts"),
                ("lockout duration", "15 minutes"),
            ),
            actions=("proves who a caller is", "limits what a caller may touch"),
            conditions=("a role is reassigned", "an employee leaves the company"),
        ),
        Domain(
            descriptor="observability of running systems",
            heads=("dashboard", "alert", "metric", "trace", "probe", "beacon", "heartbeat", "threshold"),
            unseen_head="sensor",
            properties=(
                ("sampling rate", "one in ten"),
                ("alert delay", "5 minutes"),
                ("history depth", "13 months"),
                ("scrape interval", "15 seconds"),
            ),
            actions=("collects measurements from services", "raises a notice when values drift"),
            conditions=("noise hides real incidents", "a new service is onboarded"),
        ),
        Domain(
            descriptor="release delivery to environments",
            heads=("pipeline", "release", "canary", "artifact", "manifest", "registry", "builder", "scheduler"),
            unseen_head="hotfix",
            properties=(
                ("approval count", "2 reviewers"),
                ("rollout speed", "10 percent per hour"),
                ("build timeout", "20 minutes"),
                ("artifact retention", "60 days"),
            ),
            actions=("moves a build from commit to environment", "keeps every earlier version available"),
            conditions=("a release is blocked", "an urgent patch must skip the queue"),
        ),
        Domain(
            descriptor="retrieval of documents",
            heads=("index", "crawler", "ranker", "tokenizer", "analyzer", "completer", "corpus", "thesaurus"),
            unseen_head="spellchecker",
            properties=(
                ("refresh interval", "1 second"),
                ("result limit", "50 hits"),
                ("boost factor", "2.5 times"),
                ("ngram length", "3 characters"),
            ),
            actions=("turns text into searchable terms", "orders results by relevance"),
            conditions=("results look stale", "a language is added"),
        ),
        Domain(
            descriptor="event delivery between services",
            heads=("queue", "broker", "topic", "consumer", "producer", "mailbox", "dispatcher", "outbox"),
            unseen_head="courier",
            properties=(
                ("delivery delay", "200 milliseconds"),
                ("batch size", "100 events"),
                ("dead letter threshold", "7 failures"),
                ("ordering guarantee", "per partition"),
            ),
            actions=("moves events between services", "holds events until a receiver is ready"),
            conditions=("receivers fall behind", "a sender doubles its volume"),
        ),
    ),
    irrelevant=(
        ("sourdough starter", "hydration"),
        ("lunar eclipse", "visibility"),
        ("marathon pacing", "plan"),
        ("orchid watering", "calendar"),
        ("chess endgame", "opposition"),
        ("volcano eruption", "forecast"),
        ("violin string", "tension"),
        ("glacier retreat", "yearly figures"),
    ),
    join=" ",
    list_join=", ",
    page_template=(
        "## Compiled Truth\n{Subject} is part of {descriptor}. It {action1} and {action2}. "
        "The {prop} of the {subject} is {value}. Operators review the {subject} when {condition}. "
        "See also the {related}.\n"
    ),
    raw_template="{subject} {prop}",
    verbose_frames=(
        "could you please tell me everything you know about the {raw}, because I really need it for a project "
        "I am working on this week",
        "hi, I was wondering if you could explain the {raw} to me in detail, I have been reading a lot recently "
        "but nothing makes sense yet",
        "please give me a thorough overview of the {raw}, my manager asked me to prepare a summary and the "
        "deadline is tomorrow",
    ),
    long_frames=(
        "our team recently started investigating how the {subject} behaves under heavy use and which {prop} we "
        "should plan for, so what do we need to understand first before we decide",
        "this morning during a planning meeting somebody claimed the {subject} might be a bottleneck for us, and "
        "before we change anything I want to find out what the {prop} is and how it is supposed to work",
        "we are comparing several options for our next quarter and the {subject} comes into most "
        "discussions we have, so I would like a clear explanation of the {prop} and what depends on it",
    ),
)
