resource "azurerm_container_registry" "three_acr" {
  name                = local.acr_name
  resource_group_name = azurerm_resource_group.three_resource_group.name
  location            = azurerm_resource_group.three_resource_group.location
  sku                 = var.acr_sku
  admin_enabled       = false
}