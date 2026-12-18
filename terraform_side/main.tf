resource "azurerm_resource_group" "three_resource_group" {
  name = "${local.rg_name}"
  location = "${var.location}"
}
