resource "random_string" "suffix" {
  length  = 5
  special = false
  upper   = false
}
locals {
  name_base = lower(replace(var.project_name, "/[^a-z0-9]/", ""))

  rg_name       = "${local.name_base}_rg"
  acr_name      = "${local.name_base}acr${random_string.suffix.result}"
  aks_name      = "${local.name_base}akscluster${random_string.suffix.result}"
  keyvault_name = "bank313-kv-${random_string.suffix.result}"
  storage_name  = "${local.name_base}storage${random_string.suffix.result}"
}