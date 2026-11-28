# test-utils

前端测试共享层。断言守卫收敛各测试文件内的重复 if-throw 样板；真实翻译 mock 让测试能断言最终展示给用户的句子；风控拦截夹具让「被拦下的文字只提示一次」类测试共用同一份响应体与翻译器；假时钟 helper 让防抖 / 轮询类测试在 Testing Library 下可驱动；deferred 让测试在请求进行中观察忙碌态；假凭据 helper 让脱敏类测试在调用时才拼出形似服务商凭据的值；全局翻译器 helper 让 store / handler 经 `translateI18nKey` 交出的句子由真实语言包格式化；假 WebSocket 让流式连接类测试自己扮演服务端；终端视图替身让托管终端的界面只测自己围绕视图做的事。

| 文件                  | 地位 | 职责                                                                                                                                               | I/O/P |
| --------------------- | ---- | -------------------------------------------------------------------------------------------------------------------------------------------------- | ----- |
| `deferred.ts`         | 核心 | 由测试手动决定何时落定的 Promise（promise / resolve / reject）                                                                                     | ✅    |
| `expectDefined.ts`    | 核心 | 类型窄化断言守卫（undefined / null 两断言）                                                                                                        | ✅    |
| `fakeClock.ts`        | 核心 | 假时钟：`settle` 落地排队更新、`startFakeClock` / `stopFakeClock` 启停可被 Testing Library 驱动的 vitest 时钟、`elapse` 推进时钟                   | ✅    |
| `fakeSecrets.ts`      | 核心 | 形似服务商凭据的假值：`openAiStyleKey`、`jwtShaped` 在调用时才拼出前缀，源码里不出现完整令牌，凭据字面量闸门因此不会拦下它们                       | ✅    |
| `fakeWebSocket.ts`    | 核心 | WebSocket 替身：测试用 `open` / `receive` / `drop` 扮演服务端，用 `sent` / `closeCalls` 断言客户端做了什么（`FakeWebSocket.install()` 装成全局 `WebSocket`）  | ✅    |
| `globalTranslator.ts` | 核心 | 以真实语言包装好全局翻译器（`installGlobalTranslator(locale)`，随时可再调用切换语言）：句子由真实 ICU 格式化，语言包缺键或占位符写错会在断言处暴露 | ✅    |
| `realIntl.ts`         | 核心 | 以真实语言包构造 next-intl mock（`vi.mock` 工厂内使用，译器按语言与命名空间缓存、引用稳定）                                                        | ✅    |
| `terminalViewStub.tsx` | 核心 | 终端视图替身（顶替 `LazyTerminalView`）：渲染一个标记并记录宿主传入的属性，选中文字与焦点调用可由测试读写                                         | ✅    |
| `riskHeld.ts`         | 核心 | 风控拦截夹具：服务端 400 响应体、英文界面的拦截标题、通知服务的英文翻译器、带 JSON 内容类型的 Response                                             | ✅    |
