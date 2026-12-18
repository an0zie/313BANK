#terraform{
#    backend "azurerm"{
#        resource_group_name = "313_bank_rg"
#        storage_account_name = "313bankstorage"
#        container_name = "313bankstoragecontainer"
#        state_file_name = "terraform.tfstate"
#    }
#}