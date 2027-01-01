output "resource_group_name" {
  value = azurerm_resource_group.three_resource_group.name
}
output "acr_name" {
  value = azurerm_container_registry.three_acr.name
}
output "acr_login_server" {
  value = azurerm_container_registry.three_acr.login_server
}
output "aks_name" {
  value = azurerm_kubernetes_cluster.three_aks.name
}
output "keyvault_name" {
  value = azurerm_key_vault.three_key_vault.name
}
output "storage_account_name" {
  value = azurerm_storage_account.three_storage.name
}
output "key_vault_csi_client_id" {
  value = azurerm_kubernetes_cluster.three_aks.key_vault_secrets_provider[0].secret_identity[0].client_id

}




