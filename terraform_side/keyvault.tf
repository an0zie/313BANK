data "azurerm_client_config" "current" {}
resource "azurerm_key_vault" "three_key_vault" {
  name                        = local.keyvault_name
  resource_group_name         = azurerm_resource_group.three_resource_group.name
  location                    = azurerm_resource_group.three_resource_group.location
  tenant_id                   = data.azurerm_client_config.current.tenant_id
  rbac_authorization_enabled  = true
  purge_protection_enabled    = true
  soft_delete_retention_days  = 7
  sku_name                    = "standard"
  enabled_for_disk_encryption = true

  access_policy {
    tenant_id = data.azurerm_client_config.current.tenant_id
    object_id = data.azurerm_client_config.current.object_id
  }


}
