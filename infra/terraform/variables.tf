variable "aws_region" {
  type    = string
  default = "us-east-1"
}

variable "ambiente" {
  type    = string
  default = "dev"
  validation {
    condition     = contains(["dev", "staging", "prod"], var.ambiente)
    error_message = "ambiente deve ser dev, staging ou prod."
  }
}

variable "email_alertas" {
  type        = string
  description = "E-mail para assinatura SNS de alertas"
}

variable "tamanho_maximo_mb" {
  type    = number
  default = 100
}

variable "lambda_timeout_processamento" {
  type    = number
  default = 900
}
