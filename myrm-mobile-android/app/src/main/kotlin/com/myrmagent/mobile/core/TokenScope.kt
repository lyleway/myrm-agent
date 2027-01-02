package com.myrmagent.mobile.core

enum class TokenScope {
    ACTIVE,
    HUB,
    CHAT,
}

interface TokenActivator {
    suspend fun activate(scope: TokenScope, chatId: String?)
}
