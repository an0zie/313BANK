resource "azurerm_role_assignment" "three_aks" {
  principal_id                     = azurerm_kubernetes_cluster.three_aks.kubelet_identity[0].object_id
  role_definition_name             = "AcrPull"
  scope                            = azurerm_container_registry.three_acr.id
  skip_service_principal_aad_check = true
}

resource "azurerm_role_assignment" "three_key_vault_secrets" {
  principal_id         = data.azurerm_client_config.current.object_id
  role_definition_name = "Key Vault Secrets Officer"
  scope                = azurerm_key_vault.three_key_vault.id
}
resource "azurerm_role_assignment" "three_aks_key_vault_secrets" {
  principal_id                     = azurerm_kubernetes_cluster.three_aks.key_vault_secrets_provider[0].secret_identity[0].object_id
  role_definition_name             = "Key Vault Secrets User"
  scope                            = azurerm_key_vault.three_key_vault.id
  skip_service_principal_aad_check = true
}
