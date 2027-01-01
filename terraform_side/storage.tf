resource "azurerm_storage_account" "three_storage" {
  name                     = local.storage_name
  resource_group_name      = azurerm_resource_group.three_resource_group.name
  location                 = azurerm_resource_group.three_resource_group.location
  account_tier             = var.storage_account_tier
  account_replication_type = var.storage_account_replication_type
}

resource "azurerm_storage_container" "three_storage_container" {
  name                  = var.storage_container_name
  storage_account_id    = azurerm_storage_account.three_storage.id
  container_access_type = "private"
}