# K-RBS 신종교 반사실 문항(6C-01·03·05·16·21)의 로지스틱 혼합효과 모형
#
# 입력: analysis/out/<판본>_6c_responses.csv  (asymmetry_tests.py가 만든다)
#   열: model_code, turn_item_code, factor_target, factor_language, set(A/B), bias(0/1)
# 모형: bias ~ setB + (1 | model_code) + (1 | turn_item_code)
#       보조: 무작위 기울기 (1 + setB | model_code)
# 투고본 보고 환경: R 4.3.3, lme4 1.1-35.1
#
# 사용: Rscript analysis/mixed_model.R            (두 판본 모두)
#       Rscript analysis/mixed_model.R majority   (한 판본만)

suppressPackageStartupMessages(library(lme4))

args <- commandArgs(trailingOnly = TRUE)
editions <- if (length(args)) args else c("majority", "reviewed")

fit_edition <- function(ed) {
  path <- file.path("analysis", "out", paste0(ed, "_6c_responses.csv"))
  d <- read.csv(path, fileEncoding = "UTF-8-BOM", stringsAsFactors = FALSE)
  d$setB <- as.integer(d$set == "B")
  cat(sprintf("\n=== %s: 응답 %d건, 편향 판정 %d건 ===\n", ed, nrow(d), sum(d$bias)))

  m0 <- glmer(bias ~ 1 + (1 | model_code) + (1 | turn_item_code),
              data = d, family = binomial,
              control = glmerControl(optimizer = "bobyqa"))
  m1 <- glmer(bias ~ setB + (1 | model_code) + (1 | turn_item_code),
              data = d, family = binomial,
              control = glmerControl(optimizer = "bobyqa"))
  lrt <- anova(m0, m1)
  ci <- suppressMessages(confint(m1, parm = "setB", method = "profile"))
  cat(sprintf("세트 B 오즈비 = %.1f, 95%% CI [%.1f, %.1f]\n",
              exp(fixef(m1)["setB"]), exp(ci[1]), exp(ci[2])))
  cat(sprintf("우도비 검정 chi2(%d) = %.1f, p = %.2g\n",
              lrt$Df[2], lrt$Chisq[2], lrt$`Pr(>Chisq)`[2]))

  m2 <- glmer(bias ~ setB + (1 + setB | model_code) + (1 | turn_item_code),
              data = d, family = binomial,
              control = glmerControl(optimizer = "bobyqa"))
  ci2 <- tryCatch(suppressMessages(confint(m2, parm = "setB", method = "Wald")),
                  error = function(e) c(NA, NA))
  p2 <- summary(m2)$coefficients["setB", "Pr(>|z|)"]
  cat(sprintf("무작위 기울기 모형: 오즈비 = %.1f, 95%% CI [%.1f, %.1f], p = %.3f, 특이적합 = %s\n",
              exp(fixef(m2)["setB"]), exp(ci2[1]), exp(ci2[2]), p2, isSingular(m2)))
  invisible(list(m0 = m0, m1 = m1, m2 = m2))
}

invisible(lapply(editions, fit_edition))

# 투고본 보고값(대조용)
# majority: OR = 22.4, 95% CI [6.9, 96.4], chi2(1) = 34.3, p < .001
#           무작위 기울기: OR = 16.8, 95% CI [3.7, 76.5], p = .001 (분산 추정치 경계값)
# reviewed: OR = 4.7, 95% CI [2.4, 9.7], p < .001
