resource "azurerm_kubernetes_cluster" "three_aks" {
  name                = local.aks_name
  location            = azurerm_resource_group.three_resource_group.location
  resource_group_name = azurerm_resource_group.three_resource_group.name
  dns_prefix          = var.aks_dns_prefix

  node_provisioning_profile {
    mode = "Manual"
  }

  default_node_pool {
    name       = "default"
    node_count = 1
    vm_size    = var.aks_vm_size

  }
  identity {
    type = "SystemAssigned"
  }
  key_vault_secrets_provider {
    secret_rotation_enabled = false
  }
  tags = var.tags


}