"""AI domain errors mapped to standard API error envelopes via AppError."""

from __future__ import annotations

from app.errors import AppError


class AiDisabledError(AppError):
    def __init__(self, message: str = "AI 未配置或未启用模型密钥", details: dict | None = None) -> None:
        super().__init__("ai_not_configured", message, 409, details)


class ExternalConsentRequired(AppError):
    def __init__(self, message: str = "外发材料前须显式同意发送外部模型", details: dict | None = None) -> None:
        super().__init__("external_consent_required", message, 409, details)


class BudgetExceededError(AppError):
    def __init__(self, message: str = "超出任务预算上限", details: dict | None = None) -> None:
        super().__init__("budget_exceeded", message, 409, details)
        self.job_id = (details or {}).get("job_id") if isinstance(details, dict) else None


class AiProviderError(AppError):
    def __init__(
        self,
        message: str = "AI 模型服务调用失败",
        *,
        retryable: bool = False,
        details: dict | None = None,
    ) -> None:
        super().__init__("ai_provider_error", message, 502, details)
        self.retryable = bool(retryable)


class AiOutputInvalid(AppError):
    def __init__(self, message: str = "AI 输出未通过格式校验", details: dict | None = None) -> None:
        super().__init__("ai_output_invalid", message, 502, details)
