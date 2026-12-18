variable "project_name"  {
  type        = string
  default     = "313_bank"
  description = "the name of the Devops project"
}
variable "location" {
  type        = string
  default     = "UK South"
  description = "the location of the Devops project"
}
variable "acr_sku" {
  type        = string
  default     = "Basic"
  description = "the SKU of the Azure Container Registry"
}
variable "aks_vm_size" {
  type        = string
  default     = "Standard_B2ats_v2"
  description = "the VM size of the Azure Kubernetes Service"
}
variable "tags" {
  type        = map(string)
  default     = {
    environment = "Dev"
    owner       = "313bank"
  }
  description = "the tags for the resources"
}
variable "aks_dns_prefix" {
  type        = string
  default     = "aks313bank00313"
  description = "the DNS prefix for the Azure Kubernetes Service"
}
variable "storage_account_tier" {
  type        = string
  default     = "Standard"
  description = "the tier of the Azure Storage Account"
}
variable "storage_account_replication_type" {
  type        = string
  default     = "LRS"
  description = "the replication type of the Azure Storage Account"
}
variable "storage_container_name"{
    type = string
    default = "313bankstoragecontainer"
    description = "the name of the Azure Storage Container"
    }